#!/bin/sh
set -eu

# Docker's loopback port proxy connects from the ingress bridge gateway.
CHACO_INGRESS_GATEWAY=$(ip -4 route show default | cut -d ' ' -f 3)
export CHACO_INGRESS_GATEWAY
exec /docker-entrypoint.sh "$@"
