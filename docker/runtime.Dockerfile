# syntax=docker/dockerfile:1
# Base image for released vehicle apps: the Python client and the gRPC C++ runtime, nothing else.
# Same distribution as the build host, so C++ binaries find the libraries they were linked against.
FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv libgrpc++1.51t64 libprotobuf32t64 \
    && rm -rf /var/lib/apt/lists/* && python3 -m venv /opt/venv && useradd --uid 10001 --no-create-home app
# The optional secret is a CA bundle for networks that intercept TLS (pattern reused from RDL TestBridge).
RUN --mount=type=secret,id=ca_bundle \
    if [ -f /run/secrets/ca_bundle ]; then export PIP_CERT=/run/secrets/ca_bundle; fi && \
    /opt/venv/bin/pip install --no-cache-dir kuksa-client==0.6.0
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 LISTEN_HOST=127.0.0.1
