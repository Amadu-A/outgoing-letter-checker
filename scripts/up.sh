#!/usr/bin/env bash
# scripts/up.sh
# Повторный запуск сохраняет БД, документы, версии и секреты.
set -euo pipefail
source "$(dirname "$0")/common.sh"
umask 077
mkdir -p app/static/fonts "$data"/{checks,templates,inbox}
if [[ "$mode" == server ]]; then
    docker network inspect ai-shared >/dev/null
    broker=$(setting RABBITMQ_CONTAINER)
    docker exec "$broker" rabbitmqctl -s list_permissions -p outgoing-letter-checker | grep -q '^outgoing-letter-checker[[:space:]]'
fi
if [[ -z $("${dc[@]}" ps -q web) ]]; then
    python3 - "$bind" "$port" <<'PY'
import socket,sys
with socket.socket() as sock:
    sock.bind((sys.argv[1],int(sys.argv[2])))
PY
fi
"${dc[@]}" build api
# Проверяем загрузку нового приложения с UID сервиса до замены работающего API.
"${dc[@]}" run --rm --no-deps -T api python -c 'from app.main import api'
"${dc[@]}" up -d --wait postgres
"${dc[@]}" run --rm --no-deps tools migrate
"${dc[@]}" run --rm --no-deps tools import
"${dc[@]}" up -d --wait --wait-timeout 180 api worker web
curl --fail --retry 8 --retry-delay 3 --silent --show-error "http://$bind:$port/health/ready"
echo
