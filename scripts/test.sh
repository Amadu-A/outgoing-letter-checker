#!/usr/bin/env bash
# scripts/test.sh
# Реальные миграции и интеграционные сценарии запускаются в отдельной БД в памяти.
set -euo pipefail
source "$(dirname "$0")/common.sh"
git diff --check
python3 scripts/compose_check.py
export TEST_DB_PASSWORD TEST_ONEC_KEY TEST_CSRF
TEST_DB_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_hex(32))')
TEST_ONEC_KEY=$(python3 -c 'import secrets;print(secrets.token_hex(32))')
TEST_CSRF=$(python3 -c 'import secrets;print(secrets.token_hex(32))')
testdc=(docker compose --project-name "outgoing-letter-checker-qa-$$" --env-file .env.example --env-file .env -f compose.test.yaml)
# Стек уникален для запуска и не имеет постоянных volumes.
trap '"${testdc[@]}" down' EXIT
"${testdc[@]}" config --quiet
"${testdc[@]}" run --rm -T tester sh -ec 'mkdir -p .tmp/temp .tmp/coverage; ruff check app tests; ruff format --check app tests; python -m pytest -q --tb=short --cov=app --cov-branch'
if command -v node >/dev/null; then node --test tests/ui.test.mjs; fi
