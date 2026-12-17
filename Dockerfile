# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.13.17 AS uv

FROM docker.io/library/python:3.15-slim-trixie AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM docker.io/library/python:3.15-slim-trixie
# renovate: datasource=github-releases depName=rclone/rclone
ARG RCLONE_VERSION=v1.76.1
ARG TARGETARCH
RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        ca-certificates curl unzip ghostscript openssh-client \
        tesseract-ocr tesseract-ocr-eng \
    && curl --fail --location --silent --show-error --output /tmp/rclone.zip \
        "https://downloads.rclone.org/${RCLONE_VERSION}/rclone-${RCLONE_VERSION}-linux-${TARGETARCH}.zip" \
    && unzip -j /tmp/rclone.zip '*/rclone' -d /usr/local/bin \
    && rm /tmp/rclone.zip \
    && apt-get purge --yes curl unzip \
    && apt-get autoremove --yes \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 1000 --user-group --no-create-home --home-dir /tmp app

COPY --from=build /app/.venv /app/.venv
COPY docs/filing-standard.md /app/share/docs/filing-standard.md
COPY pi /app/share/pi

ARG PI_BUNDLE_VERSION=dev
# HOME points at /tmp because the root filesystem is read-only in the cluster; Claude Code and
# rclone keep only throwaway state there.
ENV PATH=/app/.venv/bin:$PATH \
    HOME=/tmp \
    SCAN_PROCESSOR_SHARE=/app/share \
    PI_BUNDLE_VERSION=${PI_BUNDLE_VERSION}

# The ssh client refuses to run for a user ID without an account entry, hence the named user.
USER 1000:1000
EXPOSE 8080
ENTRYPOINT ["scan-processor"]
CMD ["serve"]
