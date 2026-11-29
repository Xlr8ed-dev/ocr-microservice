#!/usr/bin/env bash
#
# Manage the OCR service stack (api, celery-worker, redis) for one environment
# (qa / prod), on the server it runs on.
#
# The image is built here, from the checked-out code. There is no registry.
#
# `deploy` runs build, up, status, and never migrates. If the new code needs
# migrations, back up the database, then:
#   ./deployment/manage.sh qa build
#   ./deployment/manage.sh qa migrate
#   ./deployment/manage.sh qa deploy
#
# Usage:
#   ./deployment/manage.sh <qa|prod> <command> [args]
#   ./deployment/manage.sh qa deploy
#   ./deployment/manage.sh qa logs api celery-worker
#   ./deployment/manage.sh qa exec api bash
#   ./deployment/manage.sh qa exec redis redis-cli
#   ./deployment/manage.sh prod alembic current

set -euo pipefail

BASE_DIR="$(cd "$(dirname "$0")" && pwd)" # .../deployment
REPO_ROOT="$(cd "$BASE_DIR/.." && pwd)"   # project root

usage() {
  cat <<USAGE
Usage: $0 <qa|prod> <command> [args]

  build     build the image from the checked-out code
  migrate   apply pending migrations (alembic upgrade head) with that image.
            Back up the database first. See "Database migrations" in README.md
  seed      add or update the built-in extraction templates
  up        start or update the stack and wait until it is healthy
  deploy    build + up + status -- never migrates; run migrate yourself
  down      stop and remove all containers, including leftover ones, and
            delete old unused images (saved data is kept)
  restart   restart containers in place -- does NOT re-read .env, use up for that
  logs      follow logs, optionally for named services
  status    show the containers, their health, and the image ID each one runs
  exec      run a command in a running container, e.g. exec api bash
  alembic   run any alembic command in a one-off container, e.g. alembic current
USAGE
}

if [ $# -lt 2 ]; then
  usage
  exit 1
fi

ENV="$1"
COMMAND="$2"
shift 2

case "$ENV" in
  qa | prod) ;;
  *)
    echo "error: unknown environment '$ENV' -- use qa or prod" >&2
    exit 1
    ;;
esac

# The compose files set their own project name (ocr-service-qa or
# ocr-service-prod), so every command here only touches this project's
# containers, never another stack on the same server.
# --env-file is needed for the ${...} values in the compose files, such as
# ${BACKEND_PORT}. Without it compose would look in the compose file's folder.
# (The containers get the same file through `env_file:`.)
DC=(docker compose --env-file "$REPO_ROOT/.env" -f "$BASE_DIR/$ENV/docker-compose.yml")

# Must match `name:` in the compose file and the image label in its build
# section. Old images are only deleted when they carry this label.
PROJECT="ocr-service-$ENV"

# Every compose command reads the .env file, so nothing works without it.
if [[ ! -s $REPO_ROOT/.env ]]; then
  echo "error: $REPO_ROOT/.env is missing or empty (copy .env.template to .env and fill it in)" >&2
  exit 1
fi

prune_images() {
  # Deletes only this project's old, unnamed images. A plain
  # `docker image prune` would also delete other projects' images.
  docker image prune -f --filter "label=ocr-service.project=$PROJECT"
}

build() {
  echo "==> Building $(git -C "$REPO_ROOT" rev-parse --short HEAD) for $ENV"
  "${DC[@]}" build
}

# Runs one command in a new, temporary api container. --no-deps: it only needs
# the database, so redis is not started for it.
run_once() {
  "${DC[@]}" run --rm --no-deps api "$@"
}

migrate() {
  # Uses the new image but runs before `up`, so if the migration fails, the
  # new code never starts. The old release is still running during the
  # migration, so every migration must also work with the old code.
  echo "==> Applying migrations"
  run_once alembic upgrade head
}

up() {
  echo "==> Starting $ENV"
  # Do not print container logs on failure. If this output goes into a CI log,
  # anyone with read access to it could see them, and a settings error prints
  # the bad value. Read the logs on the server instead.
  if ! "${DC[@]}" up -d --remove-orphans --wait --wait-timeout 300; then
    "${DC[@]}" ps
    echo "error: $ENV did not become healthy -- on the server run: $0 $ENV logs" >&2
    exit 1
  fi
  # The previous image lost its name to the new build; nothing uses it now.
  prune_images
}

down() {
  echo "==> Stopping $ENV"
  # Also remove containers for services that are no longer in the compose
  # file. The redis volume (queued tasks) is kept. Only `down -v` deletes it.
  "${DC[@]}" down --remove-orphans
  prune_images
}

status() {
  "${DC[@]}" ps
  echo
  # Shows the image each container is running. After a deploy, api and
  # celery-worker should both show the new build's ID.
  "${DC[@]}" images
}

case "$COMMAND" in
  build) build ;;
  migrate) migrate ;;
  seed) run_once python -m app.scripts.seed_templates ;;
  up) up ;;
  deploy)
    build
    up
    status
    ;;
  down) down ;;
  restart) "${DC[@]}" restart "$@" ;;
  logs) "${DC[@]}" logs -f --tail 200 "$@" ;;
  status) status ;;
  exec)
    if [ $# -eq 0 ]; then
      echo "usage: $0 $ENV exec <service> <command...>" >&2
      exit 1
    fi
    "${DC[@]}" exec "$@"
    ;;
  alembic)
    if [ $# -eq 0 ]; then
      echo "usage: $0 $ENV alembic <alembic command...>" >&2
      exit 1
    fi
    run_once alembic "$@"
    ;;
  *)
    echo "error: unknown command '$COMMAND'" >&2
    usage
    exit 1
    ;;
esac
