# Two stages. `builder` has network access and build tools and only produces wheels. `runtime`
# installs those wheels without the package index and holds no source tree, tests, fixtures, build
# tools or wheel files. The build context is the allow-list in .dockerignore.
#
# The RUN mounts need BuildKit, the default builder of current Docker (DOCKER_BUILDKIT=1 otherwise).
# The base image is pinned to a digest. Update both stages together to get its security fixes.

FROM python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7 AS builder
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /build
COPY requirements.txt constraints.txt ./
# The build backend, pinned exactly as in pyproject.toml. Dependencies are wheels only.
RUN pip install -c constraints.txt "setuptools==84.2.1"
RUN pip wheel --only-binary=:all: -r requirements.txt -c constraints.txt --wheel-dir /wheels
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip wheel --no-deps --no-build-isolation -c constraints.txt --wheel-dir /wheels .

FROM python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7 AS runtime
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# Offline: only the builder's wheels are used. They are mounted, so they stay out of the image.
RUN --mount=type=bind,from=builder,source=/wheels,target=/wheels \
    --mount=type=bind,source=constraints.txt,target=/constraints.txt \
    pip install --no-index --find-links=/wheels -c /constraints.txt sentinelqa \
    && pip check
# A non-root user and a writable data directory. The CLI's default database is ./data/sentinelqa.db.
RUN groupadd --gid 10001 sentinelqa \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin sentinelqa
WORKDIR /app
RUN mkdir /app/data && chown sentinelqa:sentinelqa /app /app/data
USER 10001:10001
EXPOSE 8000
# The API only. Migrations are never run at startup: run them explicitly, for example
# `docker run IMAGE python -m sentinelqa db upgrade`. Credentials come from the environment.
CMD ["uvicorn", "sentinelqa.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
