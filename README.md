# OCR Visitor Service (backend)

FastAPI backend that reads **business cards, documents and images** (OCR) and
keeps the **event and visitor** records made from scanned cards. OCR runs in the
background with **Celery** workers. Files are stored in **Amazon S3**, an external
**AI Service** reads them, and sign-in is checked by an external **Auth
Service**.

## Contents

1. [How it works](#how-it-works)
2. [Project layout](#project-layout)
3. [Set up your machine](#set-up-your-machine) (Linux, macOS and Windows)
4. [Configuration](#configuration)
5. [Daily commands](#daily-commands)
6. [Database migrations](#database-migrations)
7. [Background work (Celery)](#background-work-celery)
8. [API overview](#api-overview)
9. [Deployment (QA and prod)](#deployment-qa-and-prod)
10. [Troubleshooting](#troubleshooting)

---

## How it works

```
 client ──► S3                  (uploads files directly, using a link from the API)
 client ──► api (FastAPI)
              │
              ├──► PostgreSQL    all data (jobs, results, events, visitors, templates)
              ├──► Auth Service  checks the user on signed-in requests
              └──► Redis ──► celery-worker ──► AI Service   (reads cards, images, text)
                                  │
                                  ├──► S3            downloads the uploaded file
                                  ├──► PostgreSQL    saves the result
                                  └──► Email Service starts a campaign (optional)
```

- The **api** answers HTTP requests. For OCR it saves a job, puts a task on the
  queue and answers `202`. The client then asks for the result until the job is
  finished.
- The **celery-worker** does the slow work and writes results straight to the
  database. There are no repeating tasks, so no celery-beat is needed.
- Records belong to a workspace (`admin_id`). A user sees only their own
  workspace, except a `SUPER_ADMIN`. An `AGENT` sees fewer records in some
  areas, for example only their own visitors.

There are two ways OCR is used:

| Flow | Starts with | What happens |
|---|---|---|
| **File jobs** | `POST /documents`, `/images`, `/extractions` | Every upload makes a *batch*, even for one file, with one job per file. `GET /batch/{id}` shows the progress |
| **Visitor cards** | `POST /visitors` | The card is read and empty visitor fields are filled in. Values typed by a person are kept. Notes are summarized, duplicates are looked for, then the visitor's workflow starts |

| Part | Technology |
|---|---|
| API | Python 3.14, FastAPI, Pydantic v2 |
| Database | PostgreSQL, SQLAlchemy 2 (async with asyncpg), Alembic |
| Background work | Celery with Redis as the queue and result store |
| Reading files | PyMuPDF, python-docx, Tesseract, and the AI Service |
| Server | uvicorn |
| Admin panel | SQLAdmin at `/admin` |
| Dependencies | [uv](https://docs.astral.sh/uv/) |
| Code quality | black, ruff and pre-commit |

## Project layout

The code is grouped by file type.

```
app/
  main.py          creates the app and registers the routers
  config.py        every setting (one `settings` object)
  database.py      database engine and sessions
  dependencies.py  who the user is, and the service token check
  admin.py         the /admin panel
  routers/         HTTP routes
  schemas/         request and response shapes
  services/        business rules, OCR pipelines and AI prompts
  models/          database tables
  tasks/           celery_app.py and the task files
  clients/         calls to the AI, SSO, Email and WhatsApp services
  flows/           the visitor workflows
  utils/           access rules, JWT checks, paging
  scripts/         seed_templates.py
alembic/           database migrations
test/              tests
samples/           sample files for the manual checks
deployment/        Dockerfile, qa and prod compose files, manage.sh
```

The document pipeline runs in this order: extract the text, find the headings,
split into parts, ask the AI to structure each part, then join the results.

**Adding a model:** create it in `app/models/` and export it from
[app/models/\_\_init\_\_.py](app/models/__init__.py). Alembic only sees models
that are loaded there.

**Adding a task file:** add it to the imports at the bottom of
[app/tasks/celery_app.py](app/tasks/celery_app.py).

`app/services/ai_service.py`, `sso_service.py` and `document_service.py` are old
code that no route uses. Use `app/clients/` for new work.

---

## Set up your machine

### What you need

| Tool | Why | Linux / macOS | Windows |
|---|---|---|---|
| **Git** | get the code | your package manager | [git-scm.com](https://git-scm.com/download/win) |
| **uv** | installs Python 3.14 and the dependencies | `curl -LsSf https://astral.sh/uv/install.sh \| sh` | `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` |
| **Docker** | runs PostgreSQL and Redis locally | Docker Engine or Docker Desktop | [Docker Desktop](https://www.docker.com/products/docker-desktop/) with the WSL 2 backend |
| **Tesseract** | reads scanned documents and checks for blurry images | `apt install tesseract-ocr` or `brew install tesseract` | install it, then set `TESSERACT_CMD` if it is not on `PATH` |

The Python version comes from [.python-version](.python-version) (3.14).

To run real OCR you also need the AI Service address and key, and S3
credentials. Ask the team for them. They go in `.env`, which is never committed.

> The setup steps were checked on Linux. The macOS and Windows notes have not
> been tested.

### Steps (Linux and macOS)

```bash
# 1. Get the code and install the dependencies
git clone <repo-url> ocr-microservice
cd ocr-microservice
uv sync

# 2. Create your settings file, then open .env and fill it in
#    (see "Values for local work" below)
cp .env.template .env

# 3. Start PostgreSQL and Redis (skip this if you already run your own)
docker compose -f deployment/test/docker-compose.yml up -d --wait

# 4. Create the tables
uv run alembic upgrade head

# 5. Add the built-in extraction templates
uv run python -m app.scripts.seed_templates

# 6. Run the API and the worker (two terminals)
uv run uvicorn app.main:app --reload
uv run celery -A app.tasks.celery_app:celery_app worker --loglevel=info

# 7. Turn on the git hooks (black, ruff and the .env check)
uv run pre-commit install
```

### Steps (Windows, PowerShell)

The steps are the same, with these differences:

- Use `Copy-Item .env.template .env` in step 2.
- Start the worker with `--pool=solo`. Celery's default pool does not work on
  Windows:
  `uv run celery -A app.tasks.celery_app:celery_app worker --loglevel=info --pool=solo`

### Values for local work

The database and Redis values match
[deployment/test/docker-compose.yml](deployment/test/docker-compose.yml). Its
ports (5434 and 6380) avoid clashing with services installed on your machine.

| Key | Value |
|---|---|
| `DATABASE_HOST` | `127.0.0.1` |
| `DATABASE_PORT` | `5434` |
| `DATABASE_NAME` | `ocr_service` |
| `DATABASE_USER` | `ocr_service` |
| `DATABASE_PASSWORD` | `ocr_service` |
| `CELERY_BROKER_URL` | `redis://127.0.0.1:6380/0` |
| `CELERY_RESULT_BACKEND` | `redis://127.0.0.1:6380/0` |
| `AUTH_MODE` | `mock` if you have no Auth Service. **Local use only** |
| `DOCS_ENABLED` | `true` to get `/docs` |

The other placeholders in the template are enough to start the app. OCR jobs need
real `AI_SERVICE_*` and `AWS_*` values.

### Check that it works

```bash
curl http://localhost:8000/healthz
# {"status":"ok"}
```

With `DOCS_ENABLED=true`, open <http://localhost:8000/docs> for the interactive
API docs.

A signed-in route without sign-in details is refused. With `AUTH_MODE=mock`, send
the user in headers (a missing header gives `422`):

```bash
curl -H "X-User-Id: 1" -H "X-User-Role: ADMIN" http://localhost:8000/templates
```

---

## Configuration

Settings are read in one place, [app/config.py](app/config.py), from `.env` or
from environment variables. Environment variables win. The template
[.env.template](.env.template) lists every key, grouped by purpose, with a
comment for each. Project settings are at the top and credentials follow.

| Group | What it holds |
|---|---|
| Application | `PROJECT_NAME`, `PROJECT_VERSION`, `DOCS_ENABLED`, `ENVIRONMENT`, `DEBUG` (prints SQL) |
| Database | `DATABASE_HOST`, `PORT`, `NAME`, `USER`, `PASSWORD`. In the password, write `@` as `%40` and `%` as `%25` |
| Celery | Queue and result addresses |
| Authentication | `AUTH_MODE`: `auth_service`, `jwt` or `mock` |
| Auth Service | Address, timeout, prefix, `SUPER_ADMIN_EMAILS` and `AUTH_ID_HASH_SALT` |
| JWT, SSO Service | Needed to start the app, even when `AUTH_MODE` is not `jwt` |
| Internal calls | `OCR_CALLBACK_URL` and `SERVICE_TOKEN` |
| AI Service, Amazon S3 | Keys, addresses and upload limits |
| Email Service, WhatsApp Service | Optional. WhatsApp is not built yet |
| Tesseract | `TESSERACT_CMD` |
| Admin panel | `/admin` login. See the warning below |
| CORS | `CORS_ALLOWED_ORIGINS`. Empty turns CORS off |
| Docker | `BACKEND_PORT`, `UVICORN_*`, `CELERY_CONCURRENCY`. Used only by the stacks in `deployment/` |

Rules:

- Never commit `.env`. A pre-commit hook refuses it.
- A new app setting goes in **both** the `Settings` class and `.env.template`,
  and new groups go at the bottom of the template. The Docker group is only in
  the template, because the app code does not read it.
- Do not leave a number or a true/false setting empty. The app will not start.
- Do not change `AUTH_ID_HASH_SALT` once data is saved. Users would lose access
  to their records.
- `AUTH_MODE=mock` trusts any user the caller names. The app refuses it only when
  `ENVIRONMENT=production`, so never use it on a shared server.

> **Admin login warning:** the admin login code does not read `.env`. Set
> `ADMIN_USERNAME`, `ADMIN_PASSWORD` and `ADMIN_SECRET_KEY` as real environment
> variables of the API process. Without them the login is `admin` / `admin`.
> The Docker stacks in `deployment/` do this for you from `.env`, so there you
> only need to fill them in with strong values.

---

## Daily commands

| Task | Command |
|---|---|
| Install or update dependencies | `uv sync` |
| Add a dependency | `uv add <package>` (add `--dev` for tools) |
| Run the API with reload | `uv run uvicorn app.main:app --reload` |
| Run the worker | `uv run celery -A app.tasks.celery_app:celery_app worker --loglevel=info` |
| Check style (**changes files**) | `uv run pre-commit run --all-files` |
| Check without changing files | `uv run black --check app test alembic` and `uv run ruff check app test alembic` |

`black` and `ruff` both pass. The `ruff` settings are in
[pyproject.toml](pyproject.toml). They allow FastAPI's `Depends(...)` defaults
and the class settings in `app/admin.py`. Where an error is caught broadly on
purpose, a `# noqa` comment gives the reason.

> `ruff --fix` can remove an import that looks unused but is needed. Never remove
> `import app.models  # noqa: F401` from [alembic/env.py](alembic/env.py).
> Without it, a new autogenerated migration could drop every table.

### Tests

The tests need no database, Redis or outside service. They do need every required
setting, from `.env` or the environment (dummy values are fine), and these two:

```bash
AUTH_MODE=auth_service CORS_ALLOWED_ORIGINS=http://localhost:3000 \
  uv run pytest --ignore=test/test_business_card_ocr.py

uv run pytest test/test_ocr_jobs.py                       # one file
uv run pytest test/test_cors.py::test_parses_json_array   # one test
```

`test/test_business_card_ocr.py` is out of date and cannot load.

The `verify_*.py` files in the root are manual checks, and `check_*.py` need a
live database.

> **Danger:** `reset_db.py` **deletes and recreates** the local database
> `ocr-service-local`.

## Database migrations

```bash
uv run alembic upgrade head                                # apply everything (see the warnings)
uv run alembic current                                     # which revision is the database on
uv run alembic revision --autogenerate -m "short message"  # after changing a model
uv run alembic heads                                       # must show exactly one head
uv run alembic check                                       # fails if models and migrations differ
```

Two known problems:

1. **Migration `805873735a30` deletes data.** It starts by dropping the
   `batches`, `extractions`, `document_ocr_jobs`, `image_ocr_jobs`,
   `document_analyses` and `image_analyses` tables. Before upgrading a database
   that is older than this migration, back it up.
2. **`alembic check` reports index differences on a migrated database.** It
   lists `job_id` on `document_ocr_jobs` and `image_ocr_jobs`, and
   `analysis_id` on `document_analyses` and `image_analyses`. The models expect
   one unique index. The migrations create a unique constraint and a separate
   non-unique index. Values are still unique. An autogenerated migration will
   include these changes until a migration fixes them.

Read an autogenerated migration before you commit it. Autogenerate can miss
renames and data changes, and it does not fill in data for new required columns.
Check `alembic heads` before you commit, because two branches that each add a
migration give two heads. Never edit a migration that has been applied.

## Background work (Celery)

The app uses Celery's default queue and Redis for both the queue and the results.
Task files are in [app/tasks/](app/tasks/).

| Task | What it does | Started by |
|---|---|---|
| `document.run_ocr` | Reads a PDF, DOCX or TXT file into structured blocks | `POST /documents` |
| `image.run_ocr` | Reads one image | `POST /images` |
| `extraction.run` | Fills a template's fields from a document or image | `POST /extractions` |
| `analysis.run_document` | Summarizes and labels a finished document job | `POST /documents/{job_id}/analyze` |
| `analysis.run_image` | Summarizes and labels a finished image job | `POST /images/{job_id}/analyze` |
| `ocr.run_primary` | Reads a visitor's main card (front and back) | `POST /visitors` |
| `ocr.run_secondary` | Reads a visitor's other cards | `POST /visitors` |
| `workflow.run` | Runs the visitor's workflow steps | `ocr.run_primary`, when it finishes |

Tasks that call the AI Service try again if the call fails. `workflow.run` does
not retry.

Visitor workflows are defined in
[app/flows/registry.py](app/flows/registry.py):

| Flow | Steps |
|---|---|
| `ocr_only` (default) | Read the card and save the visitor |
| `visitor_quick_scan` | Same, saved as a workflow run |
| `visitor_full` | Then WhatsApp and an email campaign, if turned on in the request |

The WhatsApp step always fails because it is not built. A failed step stops the
workflow, so the email step does not run after it.

**Known issue:** a task is queued before the new job is saved to the database. A
very fast worker may not find the job, which could leave it `pending`. This was
found by reading the code and has not been reproduced.

## API overview

Interactive docs are at `/docs` (Swagger) and `/redoc` when
`DOCS_ENABLED=true`. Routes have no version prefix.

With `AUTH_MODE=auth_service`, signed-in routes need three things from the
caller: an `Authorization: Bearer <token>` header, an `X-User-Id` header (the
Auth Service user UUID) and an `X-Device-Fingerprint` header.

No sign-in is needed for `/healthz`, `/readyz`, `/documents/types` and
`/images/types`. `/internal/*` needs an `X-Service-Token` header instead.

| Area | Paths | What it does |
|---|---|---|
| Sign-in | `/auth/me` | Shows who the caller is |
| Uploads and files | `/uploads/presign`, `/files/signed-url` | Get a link to upload a file to S3, or to view it |
| Documents | `/documents` | PDF, DOCX and TXT OCR, with export. Types: `/documents/types` |
| Images | `/images` | JPG, PNG and WEBP OCR. Types: `/images/types` |
| All OCR jobs | `/ocr/jobs` | One list of document and image jobs |
| Extractions | `/extractions` | Template-based extraction, field editing and export |
| Templates | `/templates` | List the built-in templates (read only) |
| Analysis | `/documents/{id}/analyze`, `/images/{id}/analyze`, `/document-analyses/{id}`, `/image-analyses/{id}` | Summaries and labels |
| Batches | `/batch` | Progress of file jobs |
| Stats | `/stats/overview`, `/stats/needs-review` | Extraction numbers |
| Events | `/events` | Manage events |
| Visitors | `/visitors` | Manage visitors, see duplicates and workflow status |
| Workflows | `/flows`, `/workflows/{run_id}` | List flows, see one run |
| Internal | `/internal/ocr/callback` | Not built yet |
| Health | `/healthz`, `/readyz` | Both only show that the API is running. They do not check the database or Redis |

`POST /workflows/{flow_name}` and `GET /workflows/{run_id}` are not built yet.
Use `GET /visitors/{txn_id}/workflow` to see a visitor's workflow.

---

## Deployment (QA and prod)

Each environment is one compose file with three services:

| Service | Role |
|---|---|
| `api` | The FastAPI server (uvicorn) |
| `celery-worker` | Runs the queued OCR tasks |
| `redis` | The Celery queue. Data lives in a Docker volume |

`api` and `celery-worker` use the same image. There is no celery-beat, because
there are no repeating tasks. PostgreSQL is **not** part of the stack. It is
hosted elsewhere.

Files: [deployment/qa/docker-compose.yml](deployment/qa/docker-compose.yml),
[deployment/prod/docker-compose.yml](deployment/prod/docker-compose.yml),
[the Dockerfile](deployment/base/Dockerfile) and
[manage.sh](deployment/manage.sh). The image is built on the server from the
checked-out code. There is no registry. Keep the two compose files in step.

> **Before the first deploy**, know that `migrate` does not work on an empty
> database, and can delete data on an old one. See
> [Database migrations](#database-migrations).

### First-time server setup

1. Install Docker with the Compose plugin, and clone the repo.
2. Copy `.env.template` to `.env` and fill it in. Read the notes in its
   **Docker** group. In short:
   - `DATABASE_HOST` must work from inside a container, where `localhost` is the
     container itself. For a database on the same machine, use
     `host.docker.internal`. The database must accept connections from Docker.
   - Leave `TESSERACT_CMD` empty.
   - Set strong values for the three `ADMIN_*` keys and `SERVICE_TOKEN`.
   - Set `AUTH_MODE`. Do not use `mock` on a server.
3. Set `BACKEND_PORT` to a free port and point the reverse proxy (nginx) at it.
   The port is open on `127.0.0.1` only, so the proxy must be on the same
   machine.

The stack sets some values itself, whatever `.env` says: the Celery addresses
(its own Redis), `CELERY_TASK_ALWAYS_EAGER=false`, and `ENVIRONMENT` (`staging`
for qa, `production` for prod). Prod also sets `DEBUG=false` and refuses
`AUTH_MODE=mock`. **QA does not refuse it.**

### Commands

Run from the repo root on Linux or macOS. `manage.sh` needs bash.

```bash
./deployment/manage.sh qa build        # build the image from the checked-out code
./deployment/manage.sh qa migrate      # apply migrations (only when there are new ones)
./deployment/manage.sh qa seed         # add or update the extraction templates
./deployment/manage.sh qa deploy       # build + start + show status
./deployment/manage.sh qa status
./deployment/manage.sh qa logs api celery-worker
./deployment/manage.sh qa exec api sh
./deployment/manage.sh qa alembic current
./deployment/manage.sh qa down
```

Use `prod` instead of `qa` for production. `deploy` never migrates. When the new
code has migrations, back up the database, then run `build`, `migrate` and
`deploy`. To go back to an older release, check out that commit and run
`deploy` again. This does not undo migrations. Do not run `docker compose down
-v` on a server: it deletes the queued tasks.

If the API is served under a path such as `/ocr`, set
`UVICORN_ROOT_PATH=/ocr`, and make the proxy remove `/ocr` before passing each
request on.

### Sizing

| Setting | Default | Note |
|---|---|---|
| `UVICORN_WORKERS` | 2 | Each API process can open up to 30 database connections. The Celery worker needs connections too |
| `CELERY_CONCURRENCY` | 2 | Tasks run at the same time. Large scanned files need a lot of memory |
| CPU and memory limits | api 2 CPU / 1 GB, worker 2 CPU / 2 GB | Set in the compose files. These are starting values that have not been load tested |

### How the image stays small and builds fast

- Two stages: uv installs the packages in the first, and only the result is
  copied to the final image. Dev tools are left out.
- Layers go from least to most changing: system packages, Python packages,
  migrations, then `app/`. A code change rebuilds only the code layers.
- Python packages are installed again only when `pyproject.toml`, `uv.lock` or
  `.python-version` change, and downloads are cached between builds.
- [.dockerignore](.dockerignore) blocks everything except what the image needs,
  so `.env` is never sent to Docker. **A new file or folder that the image needs
  must be allowed there.**
- Only the English Tesseract data is installed. For another language, add its
  `tesseract-ocr-<code>` package in the Dockerfile and use it in the code.
- Only the S3 and STS parts of `botocore` are kept. **To use another AWS
  service, update the Dockerfile.**

On a Linux x86-64 test machine the image was **453 MB**. A rebuild after a code
change took under 1 second. A first build took about 20 seconds on a fast
connection; expect longer on a new server.

### What has been tested

The QA stack was run locally with placeholder values and a temporary database.
All services became healthy, a task went from the API through Redis to the
worker, Tesseract read a test image, and a path prefix worked. `manage.sh` was
checked for syntax only. No real server, AI Service, S3 upload or production
deploy has been tested.

### CI deploy

[.github/workflows/deploy.yml](.github/workflows/deploy.yml) is **not ready**:

- It stops the containers before building, so the service is down during the
  build.
- Its title and comments still describe another project.

---

## Troubleshooting

| Problem | Cause and fix |
|---|---|
| The app stops at startup with `Field required` | A required key is missing from `.env`. Compare it with `.env.template` |
| Startup error about a number or true/false value | That key is empty or wrong in `.env`. Give it a value, or remove the line to use the default |
| `/docs` gives `404` | Set `DOCS_ENABLED=true` and restart |
| The browser shows a CORS error | Add the frontend address to `CORS_ALLOWED_ORIGINS`, with no trailing slash, and restart |
| `401` on every request | With `auth_service`, send all three headers. A token only works with the device fingerprint it was made with |
| `503 Authentication service unavailable` | The Auth Service cannot be reached or answered wrongly. Check `AUTH_SERVICE_URL` |
| A job stays `pending` | Check that the worker is running and uses the same `CELERY_BROKER_URL` as the API. Also see the known issue under [Background work](#background-work-celery) |
| A task fails when `CELERY_TASK_ALWAYS_EAGER=true` | These tasks cannot run inside an API request. Set it to `false` and run a worker |
| A Tesseract "not found" error | Install Tesseract, or set `TESSERACT_CMD` to its full path |
| The git hook blocks a commit with `ruff` errors | Run `uv run ruff check .` and fix what it lists. The hook may also have fixed some files; stage them again |
| A container cannot reach the database | `DATABASE_HOST` is `localhost`. Use the real host, or `host.docker.internal` for a database on the same machine. Then run `up` again, because `restart` does not re-read `.env` |
| `UnknownServiceError` from boto3 in Docker | The image keeps only the S3 and STS parts of `botocore`. Update the Dockerfile |
| A Docker build cannot find a new file | Allow it in `.dockerignore` and copy it in the Dockerfile |
| The `.env` commit check cannot find its script | The script is in `.claude/`, which is not in Git. Ask the team for that folder |
| `address already in use` | Another program uses the port. For local services, change the port in `deployment/test/docker-compose.yml` and in your settings. On a server, change `BACKEND_PORT` |
