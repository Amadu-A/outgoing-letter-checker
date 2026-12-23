#!/usr/bin/env bash
# scripts/rabbit.sh
# Однократная подготовка ресурсов только этого приложения. Не является частью обычного up.sh.
set -euo pipefail
source "$(dirname "$0")/common.sh"
id=outgoing-letter-checker
broker=$(setting RABBITMQ_CONTAINER)
[[ "$mode" == server && $(setting RABBITMQ_USER) == "$id" && $(setting RABBITMQ_VHOST) == "$id" ]]
[[ $(docker ps --filter label=com.docker.compose.project=shared --filter label=com.docker.compose.service=rabbitmq --filter health=healthy --format '{{.Names}}') == "$broker" ]]
ctl=(docker exec "$broker" rabbitmqctl -s)
"${ctl[@]}" version
docker exec "$broker" rabbitmq-diagnostics -q ping
users=$("${ctl[@]}" list_users)
hosts=$("${ctl[@]}" list_vhosts name)
if grep -q "^$id[[:space:]]" <<<"$users" || grep -qx "$id" <<<"$hosts"; then
    echo "Имя пользователя или vhost уже занято. Изменения запрещены." >&2
    exit 1
fi
# Справка должна разрешать вызов без пароля в аргументах.
help=$(docker exec "$broker" rabbitmqctl help add_user)
[[ "$help" == *'add_user <username> [<password>]'* ]]
password=$(python3 - <<'PY'
from pathlib import Path
import re,sys
entries=[x.split("=",1)[1] for x in Path(".env").read_text().splitlines() if x.startswith("RABBITMQ_PASSWORD=")]
if len(entries)!=1 or not re.fullmatch("[0-9a-f]{64}",entries[0]):
    sys.exit("Требуется новый проектный секрет")
sys.stdout.write(entries[0]+"\n")
PY
)
# В оболочке 4.1 stdin включается при двух аргументах. Ключ -s отключает ввод пароля.
printf '%s\n' "$password" | docker exec -i "$broker" timeout 30 rabbitmqctl add_user "$id"
unset password
users=$("${ctl[@]}" list_users)
grep -Eq "^$id[[:space:]]+\\[\\]$" <<<"$users"
perms=$("${ctl[@]}" list_user_permissions "$id")
[[ -z "$perms" ]]
"${ctl[@]}" add_vhost "$id"
"${ctl[@]}" set_permissions -p "$id" "$id" '.*' '.*' '.*'
"${ctl[@]}" list_permissions -p "$id"
"${ctl[@]}" list_user_permissions "$id"
