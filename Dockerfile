# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.13.17 AS uv

FROM docker.io/library/python:3.15-slim-trixie AS deps
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

FROM docker.io/library/python:3.15-slim-trixie
# renovate: datasource=github-releases depName=rclone/rclone
ARG RCLONE_VERSION=v1.76.1
ARG TARGETARCH
RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        ca-certificates curl unzip ghostscript openssh-client pngquant \
        tesseract-ocr tesseract-ocr-eng \
    && curl --fail --location --silent --show-error --output /tmp/rclone.zip \
        "https://downloads.rclone.org/${RCLONE_VERSION}/rclone-${RCLONE_VERSION}-linux-${TARGETARCH}.zip" \
    && unzip -j /tmp/rclone.zip '*/rclone' -d /usr/local/bin \
    && rm /tmp/rclone.zip \
    && apt-get purge --yes curl unzip \
    && apt-get autoremove --yes \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 1000 --user-group --no-create-home --home-dir /tmp app

# Debian packages only Tesseract's small, fast English model. This one, from the same project,
# replaces it: on hard scans it misreads fewer words, for slightly slower OCR.
ADD --chmod=644 \
    --checksum=sha256:8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba \
    https://github.com/tesseract-ocr/tessdata_best/raw/4.1.0/eng.traineddata \
    /usr/share/tesseract-ocr/5/tessdata/eng.traineddata

COPY --from=deps /app/.venv /app/.venv
COPY docs/filing-standard.md /app/share/docs/filing-standard.md
COPY pi /app/share/pi

# The project is installed in a layer of its own, so a code-only change ships a few hundred KB
# instead of the whole environment. uv and the source are mounted, not copied, to stay out of it;
# PYTHONDONTWRITEBYTECODE keeps the standard library caches of uv's compile step out as well.
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=bind,source=pyproject.toml,target=/src/pyproject.toml \
    --mount=type=bind,source=uv.lock,target=/src/uv.lock \
    --mount=type=bind,source=README.md,target=/src/README.md \
    --mount=type=bind,source=src,target=/src/src \
    --mount=type=tmpfs,target=/tmp \
    UV_PROJECT_ENVIRONMENT=/app/.venv UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never \
    PYTHONDONTWRITEBYTECODE=1 \
    uv sync --project /src --locked --no-dev --no-editable --no-cache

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
