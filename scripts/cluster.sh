#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
cd -- "$root"

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

command -v docker >/dev/null || fail 'Docker no está instalado o no está en PATH.'
docker compose version >/dev/null || fail 'Instale Docker Compose v2.'
docker info --format '{{.ServerVersion}}' >/dev/null || fail 'No se puede acceder al daemon de Docker.'

compose=(docker compose -f "$root/compose.yaml")
images=$("${compose[@]}" config --images) || fail 'No se pudo leer la configuración de Compose.'
declare -A checked=()
missing=0
while IFS= read -r image; do
    [[ -n "$image" && -z "${checked[$image]:-}" ]] || continue
    checked[$image]=1
    if ! docker image inspect "$image" >/dev/null 2>&1; then
        printf 'Imagen local no disponible: %s\n' "$image" >&2
        missing=1
    fi
done <<< "$images"
if (( missing )); then
    fail 'Desde la raíz, con espacio suficiente: docker compose build master frontend. Después: ./scripts/cluster.sh'
fi

if "${compose[@]}" up -d --no-build --wait --wait-timeout 90 master worker1 worker2 frontend; then
    "${compose[@]}" ps || fail 'No se pudo consultar el estado de los servicios.'
    address=$("${compose[@]}" port frontend 8080) || fail 'No se encontró el puerto publicado del frontend.'
    printf 'Frontend: http://%s\n' "$address"
else
    status=$?
    printf 'Falló el arranque del clúster. Consulte docker compose logs --tail=50.\n' >&2
    "${compose[@]}" ps -a >&2 || true
    exit "$status"
fi
