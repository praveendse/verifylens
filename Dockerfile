# VerifyLens: FastAPI API + built React UI + headless Chromium, one container.
#
#   docker compose up -d --build        (see docker-compose.yml and DEPLOY.md)
#
# Runs ONE uvicorn process on purpose: SQLite allows one writer and the rate
# limits are in memory. Do not add --workers or run several replicas.
#
# Least privilege: npm runs as "node"; Python packages are wheels only (no package
# code runs while root installs them) in a root-owned venv; the app runs as uid
# 10001 and cannot change its code, packages or browser. Base images are pinned by
# digest; Dependabot proposes digest updates (.github/dependabot.yml).
# No "# syntax=" line on purpose: it made every build fetch the Dockerfile frontend
# from Docker Hub, so a Hub outage failed even no-change deploys.

# ---- 1. Build the React app (unprivileged) ---------------------------------
FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS frontend
WORKDIR /build
RUN chown node:node /build
USER node
COPY --chown=node:node frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY --chown=node:node frontend/ ./
ENV VITE_API_BASE_URL=/api/v1
RUN npm run build

# ---- 2. Runtime ---------------------------------------------------------------
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH

WORKDIR /app/backend
COPY backend/requirements-prod.txt .

# CI keeps a layer cache between builds (deploy/ci/compose.cache.yml). Without
# this, the step below would stay cached and stop picking up Debian fixes.
# deploy/ci/build.sh passes the ISO week, so it re-runs at least once a week.
# Local builds keep the default value and Docker's usual cache.
ARG SECURITY_REFRESH=local

# Root only for what needs it: apt (libatomic1 + Chromium's system libraries).
# --only-shell: headless runs use chrome-headless-shell; full Chrome (414 MB) is unused.
# --only-binary: pip installs wheels only, so no package build script runs as root.
# libatomic1 is not version-pinned: Debian removes superseded versions from the
# mirror, so a pin breaks the build at the next security update (DL3008, accepted).
# upgrade: Debian security fixes reach bookworm-security before the next base
# image is published (2026-12-01: 6 fixable HIGH in PAM, zlib, libzstd). The
# built image is what gets tested and deployed, so this does not make deploys
# less reproducible; it only makes the next build pick up newer fixes.
# hadolint ignore=DL3008
RUN echo "Debian security refresh: ${SECURITY_REFRESH}" \
 && apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends libatomic1 \
 && python -m venv "$VIRTUAL_ENV" \
 && pip install --no-cache-dir --only-binary=:all: -r requirements-prod.txt \
 && playwright install --with-deps --only-shell chromium \
 && rm -rf /var/lib/apt/lists/* /root/.cache

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin verifylens \
 && mkdir -p /data /backups \
 && chown verifylens:verifylens /data /backups

COPY backend/app/ app/
COPY backend/security/ security/
COPY backend/scripts/ scripts/
COPY --from=frontend /build/dist /app/frontend/dist

ENV DATABASE_PATH=/data/search_history.db \
    BACKUP_DIR=/backups \
    HEADLESS=true \
    FORWARDED_ALLOW_IPS=127.0.0.1

# Last, so a new commit only changes this metadata layer. deploy/remote-deploy.sh
# passes the commit; `docker inspect` then shows which commit is running.
ARG VCS_REF=unknown
LABEL org.opencontainers.image.title="verifylens" \
      org.opencontainers.image.description="VerifyLens: FastAPI API, React UI and headless Chromium" \
      org.opencontainers.image.source="https://github.com/praveendse/verifylens" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.base.name="docker.io/library/python:3.12-slim-bookworm"

# Numeric so runtimes/scanners can verify non-root without /etc/passwd (DL3066).
USER 10001:10001
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
