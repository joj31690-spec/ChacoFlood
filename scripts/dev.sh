#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
cd -- "$root"
python=${CHACOFLOOD_PYTHON:-"$root/.venv/bin/python"}
for tool in node curl; do
  command -v "$tool" >/dev/null || { printf 'Falta %s. Consulta README.md.\n' "$tool" >&2; exit 1; }
done
vite="$root/frontend/node_modules/vite/bin/vite.js"
if [[ ! -x "$python" || ! -f "$vite" ]] || ! "$python" -c 'import backend.app, uvicorn'; then
  printf 'Faltan dependencias locales. Consulta README.md.\n' >&2
  exit 1
fi
if [[ -z "${CHACOFLOOD_ENGINE:-}" ]]; then
  if ! make -C "$root/engine" -s simulators; then
    printf 'No se pudo compilar el motor. El diagnóstico sigue disponible. Consulta README.md.\n' >&2
  fi
fi
read -r api web < <("$python" - "${BACKEND_PORT:-8000}" "${FRONTEND_PORT:-5173}" <<'PY'
import socket
import sys

def choose(start, exclude=None):
    if not 1024 <= start <= 65535:
        raise ValueError('El puerto debe estar entre 1024 y 65535')
    for port in range(start, min(start+100, 65536)):
        if port == exclude:
            continue
        with socket.socket() as s:
            try:
                s.bind(('127.0.0.1', port))
            except OSError:
                continue
            return port
    raise RuntimeError(f'No hay puerto libre cerca de {start}')

api = choose(int(sys.argv[1]))
print(api, choose(int(sys.argv[2]), api))
PY
)
api_pid= web_pid=
cleanup() {
  for pid in "$web_pid" "$api_pid"; do
    [[ -z "$pid" ]] || kill "$pid" 2>/dev/null || true
  done
  for pid in "$web_pid" "$api_pid"; do
    [[ -z "$pid" ]] || wait "$pid" 2>/dev/null || true
  done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
ready() {
  local pid=$1 url=$2
  for ((i=0;i<100;i++)); do
    kill -0 "$pid" 2>/dev/null || return 1
    curl -fsS --max-time 1 "$url" >/dev/null 2>&1 && return 0
    sleep 0.15
  done
  printf 'No respondió %s\n' "$url" >&2
  return 1
}
"$python" -m uvicorn backend.app:app --host 127.0.0.1 --port "$api" &
api_pid=$!
ready "$api_pid" "http://127.0.0.1:$api/api/health"
CHACOFLOOD_API="http://127.0.0.1:$api" node "$vite" "$root/frontend" --host 127.0.0.1 --port "$web" --strictPort &
web_pid=$!
ready "$web_pid" "http://127.0.0.1:$web/api/health"
printf '\nChacoFlood: http://127.0.0.1:%s\nFastAPI: http://127.0.0.1:%s/docs\n' "$web" "$api"
wait -n "$web_pid" "$api_pid"
