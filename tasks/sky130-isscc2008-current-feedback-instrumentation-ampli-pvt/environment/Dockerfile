FROM ghcr.io/arcadia-1/circuit-bench-sky130-ngspice@sha256:ab4433f6ff4c26dd1730eddb663e5efe8fbb2a7832a637164d079655fa91fddc

COPY analog-arena/ /opt/analog-arena/
ENV PATH="/opt/analog-arena:${PATH}"
ENV SKY130_PDK_SUBCIRCUITS=/opt/analog-arena/sky130_pdk_subcircuits.txt
RUN chmod 0755 /opt/analog-arena/check_circuit.py

RUN chmod -R a+rX /opt/analog-arena

RUN useradd --create-home --uid 1000 agent
RUN printf '%s\n' 'set ngbehavior=hsa' 'set num_threads=1' > /home/agent/.spiceinit \
    && chown agent:agent /home/agent/.spiceinit

WORKDIR /app
COPY starter/ /app/
RUN rm -f /app/Dockerfile \
    && printf '%s\n' 'set ngbehavior=hsa' 'set num_threads=1' > /app/.spiceinit \
    && chmod 0755 /app/signoff/check_circuit.py \
    && find /app \( -name '.DS_Store' -o -name '._*' -o -name '__pycache__' \) -prune -exec rm -rf {} + \
    && chown -R agent:agent /app
CMD ["bash"]
