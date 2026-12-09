FROM ghcr.io/arcadia-1/circuit-bench-sky130-ngspice@sha256:ab4433f6ff4c26dd1730eddb663e5efe8fbb2a7832a637164d079655fa91fddc

COPY analog-arena/ /opt/analog-arena/
ENV PATH="/opt/analog-arena:${PATH}"
ENV SKY130_PDK_SUBCIRCUITS=/opt/analog-arena/sky130_pdk_subcircuits.txt
RUN chmod 0755 /opt/analog-arena/check_circuit.py

RUN useradd --create-home --uid 1000 agent
# ngspice reads the Sky130 models in the PDK's compatibility mode, as the grader does.
RUN printf '%s\n' 'set ngbehavior=hsa' > /home/agent/.spiceinit && chown agent:agent /home/agent/.spiceinit

WORKDIR /app
COPY starter/ /app/
RUN rm -f /app/Dockerfile \
    && chmod 0755 /app/node_rules.py \
    && find /app \( -name '.DS_Store' -o -name '._*' -o -name '__pycache__' \) -prune -exec rm -rf {} + \
    && chown -R agent:agent /app
CMD ["bash"]
