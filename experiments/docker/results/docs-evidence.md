# Documentation evidence (read 2026-11-30)

| # | Question | Finding | Source |
|---|---|---|---|
| D1 | Compose without `healthcheck:` | Compose healthcheck "works in the same way, and has the same default values, as the HEALTHCHECK Dockerfile instruction set by the service's Docker image. Your Compose file can override the values". Inheritance for the no-key case is implied, not stated: verified empirically (see PROGRESS). | docs.docker.com/reference/compose-file/ (workload spec) |
| D2 | `start_interval` | Compose 2.20.2+, Dockerfile `--start-interval` needs Engine 25.0+ (API 1.44). | docs.docker.com/reference/dockerfile/ |
| D3 | Default logging | "Docker uses the json-file logging driver"; "By default, no log-rotation is performed" (max-size -1). `local`: max-size 20m, max-file 5, compressed. | docs.docker.com/engine/logging/ |
| D4 | File secrets uid/gid/mode | "only implemented ... when the source of the secret is environment"; for `file:` "Compose uses a bind-mount ... these attributes are silently ignored." | docs.docker.com/reference/compose-file/ , compose/how-tos/use-secrets |
| D5 | `container_name` | "Compose does not scale a service beyond one container if the Compose file specifies a container_name. Attempting to do so results in an error." | docs.docker.com/reference/compose-file/services/ |
| D6 | DL3042 | Wiki asks for `--no-cache-dir`; does not mention `PIP_NO_CACHE_DIR`. pip: options map to `PIP_<UPPER_LONG_NAME>` env vars. Whether Hadolint honours the env var: tested (see results/security). | hadolint wiki DL3042; pip.pypa.io configuration + caching |
| D7 | DL3008 | "Pin versions in apt-get install"; suggests Renovate to keep pins current. | hadolint wiki DL3008 |
| D8 | Playwright in Docker | `--init` recommended; `--ipc=host` recommended for Chromium (else may run out of memory); sandbox needs non-root user + `seccomp_profile.json` (adds clone/setns/unshare). Python `chromium_sandbox` "Defaults to false". | playwright.dev/docs/docker ; playwright.dev/python/docs/api/class-browsertype |
| D9 | COPY ownership | Without `--chown`, "files are created with UID and GID of 0". `--from` not separately stated: verified empirically. | docs.docker.com/reference/dockerfile/ |
| D10 | tmpfs | Compose `tmpfs: - <path>:<options>`; tmpfs counts toward the container memory limit. Defaults for noexec/nosuid: checked in /proc/mounts. | docs.docker.com/engine/storage/tmpfs/ |
| D11 | Uvicorn proxy headers (0.54.0 source, `uvicorn/middleware/proxy_headers.py`) | Only if the peer is in `forwarded_allow_ips`; client = first host from the right of X-Forwarded-For that is not trusted. | installed package source (docs site unreachable) |
| D12 | Uvicorn shutdown (0.54.0 `server.py`) | SIGTERM: stop accepting, wait for running tasks with `timeout_graceful_shutdown` (default None = forever). Docker then SIGKILLs after the stop timeout (default 10 s). | installed package source |
| D13 | Dependabot | `docker` ecosystem supported; digest-pin updates not confirmed from the page read. | docs.github.com dependabot supported ecosystems |
