#!/usr/bin/env bash
# scripts/common.sh
# Единый порядок интерполяции настроек для тестов, запуска и служебных команд.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
mkdir -p .tmp/{temp,reports,logs,browser,coverage,ruff_cache,pycache,pytest_cache}
export TMPDIR="$PWD/.tmp/temp" PYTHONPYCACHEPREFIX="$PWD/.tmp/pycache" RUFF_CACHE_DIR="$PWD/.tmp/ruff_cache" COVERAGE_FILE="$PWD/.tmp/coverage/.coverage"
python3 scripts/configure.py local
# Читаем только открытые значения, не исполняя содержимое env.
setting(){
    local v
    v="${!1:-}"
    if [[ -z "$v" ]]; then v=$(awk -v k="$1" 'index($0,k"=")==1 {v=substr($0,length(k)+2)} END{print v}' .env.example .env); fi
    printf '%s' "$v"
}
mode=$(setting MODE)
bind=$(setting BIND_IP)
port=$(setting HTTP_PORT)
data=$(setting DATA_DIR)
dc=(docker compose --env-file .env.example --env-file .env -f compose.yaml)
if [[ "$mode" == server ]]; then
    dc+=(-f compose.server.yaml)
    python3 - "$bind" "$(setting WEB_CIDR)" "$(setting MANAGE_CIDR)" <<'PY'
import ipaddress as ip,sys
a=ip.ip_address(sys.argv[1])
net,admins=map(ip.ip_network,sys.argv[2:])
if not (a.is_private and a in net and net.is_private and admins.subnet_of(net)):
    sys.exit("Проверьте адрес и сети доступа")
PY
elif [[ "$mode" != local || "$bind" != 127.0.0.1 ]]; then
    echo "Локальный режим требует loopback" >&2
    exit 1
fi
"${dc[@]}" config --quiet
