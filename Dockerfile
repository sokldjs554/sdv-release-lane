# syntax=docker/dockerfile:1
# ReleaseLane workbench: API, UI, compilers and the pinned VSS and Databroker inputs in one image.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PROJECT_ENVIRONMENT=/opt/venv \
    RELEASELANE_CACHE=/opt/releaselane RELEASELANE_STATE=/data PATH=/opt/venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python3-venv g++ pkg-config libgrpc++-dev libprotobuf-dev protobuf-compiler-grpc git ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY pyproject.toml uv.lock ./
# The optional secret is a CA bundle for build hosts that intercept TLS (pattern reused from RDL TestBridge).
RUN --mount=type=secret,id=ca_bundle \
    if [ -f /run/secrets/ca_bundle ]; then export SSL_CERT_FILE=/run/secrets/ca_bundle PIP_CERT=/run/secrets/ca_bundle; fi && \
    python3 -m venv /opt/uv && /opt/uv/bin/pip install --no-cache-dir uv==0.11.32 && ln -s /opt/uv/bin/uv /usr/local/bin/uv && \
    uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY sdk ./sdk
COPY apps ./apps
COPY corpus ./corpus
COPY evidence ./evidence
COPY web ./web
RUN --mount=type=secret,id=ca_bundle \
    if [ -f /run/secrets/ca_bundle ]; then export SSL_CERT_FILE=/run/secrets/ca_bundle; fi && \
    uv sync --frozen --no-dev && releaselane fetch \
    && useradd --uid 10001 --create-home lane && mkdir -p /data && chown lane /data && chmod -R a+rX /opt/releaselane

# The commit the image was built from; every run recorded by this image carries it.
ARG REVISION=unknown
ENV RELEASELANE_REVISION=$REVISION
USER lane
EXPOSE 8000
VOLUME /data
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"
ENTRYPOINT ["tini", "--"]
CMD ["sh", "-c", "exec releaselane serve --host 0.0.0.0 --port ${PORT:-8000}"]
