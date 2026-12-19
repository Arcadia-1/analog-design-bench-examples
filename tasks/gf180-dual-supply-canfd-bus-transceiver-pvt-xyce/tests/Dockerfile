FROM ghcr.io/arcadia-1/circuit-bench-gf180-xyce@sha256:75603bfe5b5e76b955d7bfa0c6b5916ca477541ba9310175f6a9a6767dd85aef

WORKDIR /app

COPY test.sh /tests/test.sh
COPY pa_config.json /tests/pa_config.json
COPY layout_area_v3.py /tests/layout_area_v3.py
COPY verify.py bench.py ratings.py signoff.py check_circuit.py /app/analog_arena_tests/
RUN chmod +x /tests/test.sh
