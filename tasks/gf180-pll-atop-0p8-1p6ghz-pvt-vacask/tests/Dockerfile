FROM --platform=linux/amd64 ghcr.io/arcadia-1/circuit-bench-gf180-vacask@sha256:dc4816c33a5a84e6eec00287c31a05cda17dea42c0d16db2b1acd93b71353986

COPY kit/ /opt/pllkit/src/
RUN python3 /opt/pllkit/src/patch_passives.py "$GF180_PDK_ROOT/libs.tech/vacask/models" /opt/pllkit/models \
    && cp /opt/pllkit/src/pll_kit.lib /opt/pllkit/src/pll_inductors.lib /opt/pllkit/models/ \
    && printf '%s\n' '[Paths]' "include_path_prefix = [ \"/opt/pllkit/models\", \"$GF180_PDK_ROOT/libs.tech/vacask/models\" ]" 'module_path_prefix = [ "/usr/lib/vacask/mod" ]' > /opt/pllkit/.vacaskrc.toml \
    && cd /opt/pllkit/src && python3 pll_signoff.py --warm /opt/pllkit/osdi \
    && cd / && rm -rf /opt/pllkit/src /tmp/openvaf-crash-*.log /tmp/tmp* && chmod -R a+rX /opt/pllkit

WORKDIR /app
COPY test.sh /tests/test.sh
COPY verify.py pll_signoff.py check_circuit.py vco_div_beh.va /app/analog_arena_tests/
RUN chmod +x /tests/test.sh
