FROM ghcr.io/arcadia-1/circuit-bench-ihp-sg13g2-ngspice@sha256:9bce514e0772a72ac5db6c59b6de7de5fad40623bcc1b3571f35838018377463

RUN useradd --create-home --uid 1000 agent

WORKDIR /app
COPY starter/ /app/
RUN rm -f /app/Dockerfile \
    && cp "$IHP_PDK_ROOT/libs.tech/ngspice/.spiceinit" /app/.spiceinit \
    && cp "$IHP_PDK_ROOT/libs.tech/ngspice/.spiceinit" /app/testbench/.spiceinit \
    && chmod 0755 /app/signoff/check_circuit.py /app/signoff/run_bench.py \
    && find /app \( -name '.DS_Store' -o -name '._*' -o -name '__pycache__' \) -prune -exec rm -rf {} + \
    && chown -R agent:agent /app
CMD ["bash"]
