#!/bin/sh
set -eu

publish() {
    temp=$(mktemp "${2}.XXXXXX")
    cp "$1" "$temp"
    chmod 0644 "$temp"
    mv -f "$temp" "$2"
}

case "$1" in
    master)
        if [ "${CHACOFLOOD_DEPLOYMENT:-}" = compose ]; then
            key=/var/lib/chaco/client-private/ed25519
            [ -s "$key" ] || ssh-keygen -q -t ed25519 -N '' -f "$key"
            # The Workers can only read the public key.
            publish "$key.pub" /var/lib/chaco/client-public/authorized_keys
        fi
        exec python -m uvicorn backend.app:app --host 0.0.0.0 --port 8000
        ;;
    worker)
        umask 077
        key=/var/lib/chaco/host-private/ed25519
        [ -s "$key" ] || ssh-keygen -q -t ed25519 -N '' -f "$key"
        publish "$key.pub" /var/lib/chaco/host-public/ed25519.pub
        exec /usr/sbin/sshd -D -e -f /opt/chaco/docker/sshd_config
        ;;
    worker-health)
        test -s /var/lib/chaco/client-public/authorized_keys
        test -x /opt/chaco/engine/build/simulate-mpi
        python -c 'import socket; socket.create_connection(("127.0.0.1", 2222), 1).recv(80).startswith(b"SSH-") or exit(1)'
        ;;
    *) exec "$@" ;;
esac
