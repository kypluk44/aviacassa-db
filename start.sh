#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -e .env ]; then
    umask 077
    (
        set -C
        printf 'DB_ADMIN_PASSWORD=%s\nAPP_DB_PASSWORD=%s\n' \
          "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" > .env
    )
fi
docker compose up --build --wait
