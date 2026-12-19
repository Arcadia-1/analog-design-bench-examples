FROM ghcr.io/arcadia-1/circuit-bench-ihp-sg13g2-ngspice@sha256:9bce514e0772a72ac5db6c59b6de7de5fad40623bcc1b3571f35838018377463

WORKDIR /app

COPY test.sh /tests/test.sh
COPY pa_config.json /tests/pa_config.json
COPY layout_area_v3.py /tests/layout_area_v3.py
COPY check_circuit.py run_bench.py verify.py utils.py /app/analog_arena_tests/
RUN chmod +x /tests/test.sh /app/analog_arena_tests/check_circuit.py /app/analog_arena_tests/run_bench.py
