# Local fallback: reuse dependency layers, compile every engine variant from source.
ARG BUILD_BASE
ARG RUNTIME_BASE
FROM ${BUILD_BASE} AS build
WORKDIR /src
COPY requirements.txt /tmp/chaco-requirements.txt
RUN cmp requirements.txt /tmp/chaco-requirements.txt && /opt/venv/bin/pip check
COPY engine/ ./engine/
RUN make -C engine -j2 simulators check build/mpi-smoke \
    && { gcc --version; g++ --version; mpicc --showme:version; mpicxx --showme:version; mpirun --version; } > /versions.txt
FROM ${RUNTIME_BASE}
WORKDIR /opt/chaco
COPY --from=build /src/engine/build/simulate* /opt/chaco/engine/build/
COPY --from=build /src/engine/build/mpi-smoke /opt/chaco/engine/build/
COPY --from=build /src/engine/src/simulate.cpp /opt/chaco/engine/src/
COPY --from=build /src/engine/include/ /opt/chaco/engine/include/
COPY --from=build /versions.txt /opt/chaco/versions.txt
COPY backend/ ./backend/
COPY scripts/ ./scripts/
COPY docker/compute.sh docker/mpi-ssh.sh docker/sshd_config ./docker/
RUN chmod 0755 docker/mpi-ssh.sh && ldd engine/build/simulate-mpi \
    && python -c 'import backend.app, uvicorn; from backend.deployment import scientific_digest, scientific_sources; print(scientific_digest(scientific_sources()))'
ENTRYPOINT ["/bin/sh", "/opt/chaco/docker/compute.sh"]
