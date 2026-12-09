#!/bin/sh
set -eu
cd "$(dirname "$0")"
export COMPOSE_PROJECT_NAME="aviacassa-test-$$"
export API_PORT="${AVIA_TEST_PORT:-18099}"
export AVIA_TEST_URL="http://127.0.0.1:$API_PORT"
trap 'docker compose down -v --remove-orphans >&2' EXIT
./start.sh >&2
python3 tests/integration.py
