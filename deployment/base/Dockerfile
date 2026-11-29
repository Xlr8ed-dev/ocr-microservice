# One image runs both app services in the compose files: the API and the Celery
# worker. The default command starts the API. Compose gives the worker its own.
#
# Build from the repo root (the compose files do this). BuildKit is required.
#
# Docker reuses a layer until something in it, or above it, changes. So the
# order here is: things that rarely change first, your code last.
#   1. system packages (Tesseract) and the app user
#   2. Python packages      (change only with pyproject.toml / uv.lock)
#   3. alembic.ini, alembic/
#   4. app/                 (changes most often)
# Add new steps with this order in mind. Never copy source code above step 2.

ARG PYTHON_VERSION=3.14
# Use the same uv version as the team, or a newer one. An older uv may not be
# able to read uv.lock.
ARG UV_VERSION=0.12.5

# uv in its own stage, because ARG values do not work inside `COPY --from=`.
FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv


# ------------------ Builder: Python packages only ------------------ #
# Debian slim, not Alpine: the Python packages come ready-built for Debian, so
# nothing has to be compiled. This stage is not part of the final image.
FROM python:${PYTHON_VERSION}-slim-bookworm AS builder

WORKDIR /app

# UV_COMPILE_BYTECODE: prepare .pyc files now, so containers start faster.
# UV_LINK_MODE=copy: the uv cache is on another filesystem, so links fail.
# UV_PYTHON_DOWNLOADS=0: use this image's Python, never download another one.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

COPY --from=uv /uv /usr/local/bin/uv

# Only the three dependency files are used, so a code change never re-runs this
# step. The download cache is kept between builds and is not saved in the image,
# so adding one package does not download all the others again.
# --no-dev leaves out pytest, black, ruff and pre-commit.
# The two "find" lines make the image smaller:
#   - remove test folders shipped inside packages
#   - botocore describes every AWS service. This app only uses S3 (sts is kept
#     for AWS sign-in). If the code starts using another AWS service, add its
#     name here, or it fails with "UnknownServiceError".
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=.python-version,target=.python-version \
    uv sync --frozen --no-dev --no-install-project \
 && find /app/.venv/lib -depth -type d \( -name tests -o -name test \) -exec rm -rf {} + \
 && find /app/.venv/lib/python*/site-packages/botocore/data -mindepth 1 -maxdepth 1 -type d ! -name s3 ! -name sts -exec rm -rf {} +


# ------------------ Runtime: the final image ------------------ #
FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime

# PATH starts with the venv, so `uvicorn`, `celery` and `alembic` just work.
# The UVICORN_ values are read by uvicorn itself. Compose can change them.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    UVICORN_HOST=0.0.0.0 \
    UVICORN_PORT=8000

# Tesseract reads scanned documents and checks for blurry images. Only English
# is installed, which is what the code uses. Optional extras are left out, and
# the package lists are deleted in the same step to keep the image small.
# The app runs as a normal user, so a break-in is not root on the host.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 1001 app \
 && useradd --system --uid 1001 --gid app --no-create-home app

WORKDIR /app

COPY --link --from=builder /app/.venv /app/.venv

USER 1001:1001

EXPOSE 8000

# For the API. The worker replaces this check in the compose files.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ['UVICORN_PORT'], timeout=4)"]

# Written as a list, so the server receives the stop signal directly and can
# finish its current requests.
CMD ["uvicorn", "app.main:app"]

# Source files, from least to most changing. Keep `app` last.
COPY --link --chown=1001:1001 alembic.ini /app/alembic.ini
COPY --link --chown=1001:1001 alembic /app/alembic
COPY --link --chown=1001:1001 app /app/app
