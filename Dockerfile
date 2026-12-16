# syntax=docker/dockerfile:1
# Two stages: dependencies are installed into a virtualenv in the builder, which is copied into a slim
# runtime image. Every pinned package has a binary wheel for Python 3.14 on x86_64 (servers) and arm64
# (Mac), so no compiler is needed. tini is PID 1, so `docker stop` reaches Python as SIGTERM.

FROM python:3.14-slim AS builder
ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY requirements.txt .
RUN pip install -r requirements.txt

FROM python:3.14-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH"
RUN apt-get update \
    && apt-get install -y --no-install-recommends tini \
    && rm -rf /var/lib/apt/lists/*

# User id 1000 = the 'ubuntu' user on the servers: files it writes to the mounted logs/ and data/
# belong to ubuntu, and HOME is a real folder (/home/app), where the Mac override mounts ~/.aws.
RUN useradd --create-home --uid 1000 --user-group app
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=app:app . .
RUN mkdir -p /app/logs /app/data && chown app:app /app/logs /app/data
USER app

ENTRYPOINT ["tini", "--"]
CMD ["python", "-m", "main"]
