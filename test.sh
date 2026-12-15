#!/bin/sh
set -eu
cd "$(dirname "$0")"
export COMPOSE_PROJECT_NAME="aviacassa-test-$$"
export API_PORT="${AVIA_TEST_PORT:-18099}"
export AVIA_TEST_URL="http://127.0.0.1:$API_PORT"
cleanup() {
    result=$?
    trap - EXIT
    if [ "$result" -ne 0 ]; then
        docker compose ps --all >&2 || true
    fi
    docker compose down -v --remove-orphans >&2 || exit 1
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
./start.sh >&2
sh tests/migrations.sh
python3 tests/integration.py
