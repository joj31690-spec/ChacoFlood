FROM python:3.12.12-slim-bookworm AS build
RUN apt-get update && apt-get install -y --no-install-recommends g++ make libopenmpi-dev openmpi-bin \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY requirements.txt ./
ARG PIP_FIND_LINKS
ARG PIP_NO_INDEX
ARG PIP_TRUSTED_HOST
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt
COPY engine/ ./engine/
RUN make -C engine -j2 simulators check build/mpi-smoke \
    && { gcc --version; g++ --version; mpicc --showme:version; mpicxx --showme:version; mpirun --version; } > /versions.txt

FROM python:3.12.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 libgomp1 openmpi-bin openssh-client openssh-server time \
    && rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_*
ARG CHACO_UID=1000
ARG CHACO_GID=1000
RUN groupadd -g "$CHACO_GID" chaco && useradd -m -u "$CHACO_UID" -g chaco -s /bin/sh chaco \
    && usermod -p '*' chaco \
    && install -d /run/sshd /var/lib/chaco/host-private /var/lib/chaco/host-public \
    && install -d -m 0700 -o chaco -g chaco /var/lib/chaco/client-private \
    && install -d -m 0755 -o chaco -g chaco /var/lib/chaco/client-public
ENV PATH=/opt/venv/bin:$PATH PYTHONPATH=/opt/chaco PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /opt/chaco
COPY --from=build /opt/venv /opt/venv
COPY --from=build /src/engine/build/simulate* /opt/chaco/engine/build/
COPY --from=build /src/engine/build/mpi-smoke /opt/chaco/engine/build/
COPY --from=build /src/engine/src/simulate.cpp /opt/chaco/engine/src/
COPY --from=build /src/engine/include/ /opt/chaco/engine/include/
COPY --from=build /versions.txt /opt/chaco/versions.txt
COPY backend/ ./backend/
COPY scripts/ ./scripts/
COPY docker/compute.sh docker/mpi-ssh.sh docker/sshd_config ./docker/
RUN chmod 0755 docker/mpi-ssh.sh && ldd engine/build/simulate-mpi \
    && python -c 'import backend.app, uvicorn'
ENTRYPOINT ["/bin/sh", "/opt/chaco/docker/compute.sh"]
