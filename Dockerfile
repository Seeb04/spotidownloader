# syntax=docker/dockerfile:1

FROM debian:bookworm-slim AS quickjs
ARG QUICKJS_VERSION=v0.18.0
ARG QUICKJS_SHA256=85ded23b9fabe8c1644fc40a8d2bbdd71157affcbd807359c618cc717ee24d7d
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL "https://github.com/quickjs-ng/quickjs/releases/download/${QUICKJS_VERSION}/qjs-linux-x86_64" -o /tmp/qjs \
    && echo "${QUICKJS_SHA256}  /tmp/qjs" | sha256sum -c - \
    && install -m 0755 /tmp/qjs /usr/local/bin/qjs

FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000 \
    HOST=0.0.0.0 \
    JOB_ROOT=/tmp/ninaman-web
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=quickjs /usr/local/bin/qjs /usr/local/bin/qjs
COPY licenses/QuickJS-LICENSE.txt /usr/share/licenses/QuickJS-LICENSE.txt
WORKDIR /app
COPY requirements-web.txt ./
RUN python -m pip install --no-cache-dir -r requirements-web.txt
COPY cadence ./cadence
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c 'import os, urllib.request; urllib.request.urlopen("http://127.0.0.1:" + os.environ.get("PORT", "8000") + "/api/health", timeout=3)'
CMD ["python", "-m", "cadence.web_worker"]
