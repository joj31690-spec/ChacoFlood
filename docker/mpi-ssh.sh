#!/bin/sh
set -eu
if [ "${CHACOFLOOD_DEPLOYMENT:-}" = compose ]; then
    # Each Worker writes only its own public-key volume. Never trust a key from the network.
    known=$(mktemp)
    trap 'rm -f "$known"' EXIT
    for pub in /var/lib/chaco/hosts/*/ed25519.pub; do
        [ -s "$pub" ] || continue
        dir=${pub%/*}
        printf '[%s]:2222 %s\n' "${dir##*/}" "$(cut -d ' ' -f1-2 "$pub")" >> "$known"
    done
    ssh -F /dev/null -p 2222 -l chaco -i /var/lib/chaco/client-private/ed25519 \
        -o UserKnownHostsFile="$known" -o GlobalKnownHostsFile=/dev/null -o StrictHostKeyChecking=yes \
        -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=2 -o ServerAliveInterval=5 \
        -o ServerAliveCountMax=2 "$@"
else
    # A multi-VM deployment provides an audited OpenSSH config, keys and known_hosts.
    exec ssh -F "${CHACOFLOOD_SSH_CONFIG:?Falta CHACOFLOOD_SSH_CONFIG}" -o BatchMode=yes \
        -o StrictHostKeyChecking=yes -o ConnectTimeout=2 -o ServerAliveInterval=5 -o ServerAliveCountMax=2 "$@"
fi
