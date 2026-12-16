# syntax=docker/dockerfile:1
#
# Two images come out of this file:
#
#   docker build -t sovereign-twin .                     # the agent itself
#   docker build --target sandbox -t sovereign-twin-sandbox:latest .
#
# The second one is the image the docker sandbox runs untrusted code in. It has
# no shell utilities beyond a Python runtime, no network access at run time, and
# runs as an unprivileged user.

# ---------------------------------------------------------------- builder
FROM python:3.11-slim AS builder

ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build

COPY requirements.txt .
RUN pip wheel --wheel-dir /wheels -r requirements.txt

# ---------------------------------------------------------------- runtime
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tini \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin twin

WORKDIR /app

COPY --from=builder /wheels /wheels
COPY requirements.txt .
RUN pip install --no-index --find-links /wheels -r requirements.txt && rm -rf /wheels

COPY --chown=twin:twin . .

RUN mkdir -p /app/workspace/sandbox /app/workspace/outputs /app/data /app/skills \
    && chown -R twin:twin /app/workspace /app/data /app/skills

USER twin

HEALTHCHECK --interval=60s --timeout=10s --start-period=20s --retries=3 \
    CMD ["python", "main.py", "--tools"]

ENTRYPOINT ["/usr/bin/tini", "--", "python", "main.py"]
CMD ["--telegram"]

# ---------------------------------------------------------------- sandbox
# The container the agent runs untrusted code in. Deliberately minimal: a Python
# runtime, a non-root user, and nothing else that could be abused.
FROM python:3.11-slim AS sandbox

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8

RUN useradd --uid 65534 --user-group --no-create-home nobody 2>/dev/null || true

WORKDIR /work
USER 65534:65534

CMD ["python", "-c", "print('sovereign-twin sandbox image ready')"]
