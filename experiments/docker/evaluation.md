# VerifyLens Docker architecture evaluation

Status: DRAFT, sections A and E to M are filled in after all measurements.
Branch `experiment/docker-architecture`, source commit baef92c. All work local.

## A. Executive summary

(after measurements)

## B. Existing architecture (B, production)

```mermaid
flowchart LR
  U[Browser] -->|HTTPS| CD[Caddy on VM host]
  CD -->|127.0.0.1:8000| APP
  subgraph APP[container verifylens, uid 10001]
    UV[uvicorn, 1 process] --> FA[FastAPI API]
    UV --> SPA[React build, served by FastAPI]
    FA --> PW[Playwright + headless Chromium]
    FA --> DB[(SQLite WAL, volume /data)]
    FA --> BK[(/backups bind mount)]
  end
  PW -->|HTTPS| WP[en.wikipedia.org]
  FA -->|HTTPS| GM[Gemini API]
```

Build: stage 1 `node:22-bookworm-slim` runs `npm ci` and `vite build`; stage 2
`python:3.12-slim-bookworm` installs Python packages, Playwright system libraries and
Chromium, adds user 10001, copies code and the built UI.

Strengths (verified):
- Non-root runtime (uid 10001, no effective capabilities), `no-new-privileges`, port bound to loopback.
- App code, Python packages and browsers are root-owned: the runtime user cannot change them.
- Secrets arrive as Compose file secrets, never in the image (Trivy secret scan: 0; `.dockerignore`
  excludes `.env`, DB files, backups).
- One process by design (SQLite single writer, in-memory rate limits); fixed `container_name`
  blocks accidental scaling.
- Health check in the image; deploy waits for it and rolls back to `verifylens:previous`.

Weaknesses (verified unless marked):
- Each search leaks 2 zombie Chromium processes (uvicorn as PID 1 does not reap).
- Writable root filesystem: root (`docker exec -u 0`) can change code, packages, browsers, `/etc`.
- npm and pip run as root during the build.
- Full Chrome (414 MB) and FFmpeg are installed although only the headless shell is used (to confirm in G).
- Unbounded json-file logs (no daemon.json locally; VM daemon config unverified).
- Base images by tag, and deploys build without `--pull`, so base images are neither reproducible
  nor automatically refreshed.
- `FORWARDED_ALLOW_IPS=172.18.0.1` depends on the bridge subnet Docker happened to assign.
- Default 10 s stop timeout vs searches that can take minutes: an interrupted search stays PENDING.

## C. Experimental methodology

Hardware: Intel i7-13620H (10 cores / 16 threads), 14.8 GiB RAM, 4 GiB swap, NVMe, Ubuntu 26.04,
kernel 7.0.0-14. Docker 29.1.3 (containerd snapshotter, cgroup v2, seccomp + AppArmor),
Compose 2.40.3 (built-in BuildKit, no buildx). Host was a working laptop: browsers, VS Code and an
unrelated idle container were running; free memory and swap are recorded with every build and benchmark.

Controlled: same commit; same base image digests for every candidate (B's cached tags resolve to
the same digests); same Python 3.12.16, Node 22.23.5, pinned requirements and lockfile; same dummy
secrets, synthetic data and workload; equal resource budget (2 CPUs, 2 GiB total; E split 1.5+0.5
CPU, 1920+128 MiB; B gets `docker update --cpus 2` at runtime only); one candidate running at a time;
same Trivy 0.76.2 DB snapshot (2026-11-30 13:07 UTC) for all image scans.

Not controlled: download speed of npm, PyPI, Debian and the Playwright CDN (cold and dependency
builds are dominated by downloads); background desktop load; Wikipedia response time (used only in
functional checks, never as the performance metric).

Tools: Docker CLI, BuildKit plain logs (per-step times), cgroup v2 files (memory, CPU, pids),
a Python closed-loop load generator (`scripts/loadgen.py`), Hadolint v2.15.1, Trivy 0.76.2
(image, config, fs, secret, CycloneDX SBOM), all scanners as digest-pinned containers.

Scoring rules were written before any measurement: `scoring-rules.md`.

## D. Architecture designs

```mermaid
flowchart TB
  subgraph A[A single stage]
    a1[python base] --> a2[apt + venv + Chromium] --> a3[Node fetched, build UI as throwaway user, Node deleted, one layer] --> a4[code]
  end
  subgraph B[B baseline two stage]
    b1[node: npm ci + build as root] --> b4
    b2[python base] --> b3[apt + pip as root + Chromium] --> b4[code + UI]
  end
  subgraph C[C hardened two stage]
    c1[node: npm ci + build as node user] --> c4
    c2[python base digest] --> c3[apt + wheels-only venv + Chromium, root-owned] --> c4[code + UI, USER 10001]
  end
  subgraph D[D hardened three stage]
    d1[node: build as node user] --> d5
    d2[python-deps: venv + Chromium download as builder] --> d3
    d3[runtime: COPY chown 0:0, apt system libs] --> d5[code + UI, USER 10001]
  end
  subgraph E[E two containers]
    e1[nginx-unprivileged: UI + /api proxy] -->|bridge 172.31.250.0/24| e2[backend: C runtime without UI]
  end
```

Shared hardened runtime (A, C, D, E): read-only root filesystem, `/tmp` tmpfs (256 MB),
`cap_drop: ALL`, `no-new-privileges`, `init: true`, `pids_limit`, CPU and memory limits,
`local` log driver (10 MB x 5), `stop_grace_period: 30s`.

(sections E to M after measurements)

## N. Production-readiness remediation (audit findings), DRAFT

Status legend: Confirmed+fixed / Already addressed / False positive / Not applicable /
Accepted risk / Deferred. "Fixed" means fixed in the experimental configuration and proposed
for production (production files are unchanged).

| ID | Orig. severity | Actual applicability | Evidence | Solution | Validation | Status | Remaining risk |
|---|---|---|---|---|---|---|---|
| DPA-SUPPLY-101 `latest` tag | (audit) | Partly. Image is built on the VM, never pulled, so `latest` cannot pull an unexpected image. But a running container cannot be traced to a commit. | `remote-deploy.sh` builds locally, tags `verifylens:latest`/`previous` for rollback | Keep `latest`/`previous` (rollback depends on them); add `org.opencontainers.image.revision` label and a `verifylens:<sha>` tag | PENDING deploy sim | PENDING | Two-level rollback only |
| DPA-REL-102 no Compose health check | (audit) | False positive | Compose file has no `healthcheck:` yet every container reported `healthy` (B: 5.6 s); inspect shows image Healthcheck in `.Config` | None needed. Exec-form HEALTHCHECK (DL3025) | validate.sh, all candidates healthy | False positive | None |
| DPA-SUPPLY-003 Node base not by digest | (audit) | Confirmed | `FROM node:22-bookworm-slim` | Pin `@sha256:be979e55...` + automated digest updates | C/D/E built from digest | Confirmed+fixed (proposed) | Updates need a bot/PR cadence |
| DPA-SUPPLY-003 Python base not by digest | (audit) | Confirmed, and floating tags do not even give updates: deploy builds without `--pull`, cached tag is reused | `remote-deploy.sh`: `docker compose build` | Same as above | C/D/E built from digest | Confirmed+fixed (proposed) | Same |
| DPA-OBS-001 OCI labels | (audit) | Confirmed, low impact | no LABEL in Dockerfile | title, description, source, revision, base.name | inspect.json Labels | Confirmed+fixed | Revision label vs restart fingerprint: PENDING |
| DPA-SEC-110 writable rootfs | (audit) | Confirmed: root via `docker exec -u 0` could modify code, packages, Chromium, /etc in B | results/validate/b/root-exec.txt | `read_only: true` + `/tmp` tmpfs | A/C/D/E: Chromium, live Wikipedia, pipeline, WAL, backup all pass; root writes denied | Confirmed+fixed | tmpfs size limits (PENDING memory profile) |
| DPA-PERF-102 no CPU limit | (audit) | Confirmed | no `cpus` | Value from benchmark (PENDING) | PENDING | PENDING | |
| DPA-OBS-101 unbounded logging | (audit) | Confirmed locally: json-file, no daemon.json; Docker docs: no rotation by default. VM daemon config unverified | docker info; docs D3 | `logging: driver: local, max-size 10m, max-file 5` | inspect LogConfig on A/C/D/E | Confirmed+fixed | VM daemon.json unknown (harmless overlap) |
| DPA-OBS-102 service labels | (audit) | Mostly addressed: containers inherit image OCI labels; Compose adds `com.docker.compose.*` | inspect.json Labels | No extra labels | inspect | Already addressed (via OBS-001) | None |
| DPA-DEPLOY-102 fixed container_name | (audit) | False positive for this system: single replica is required (SQLite single writer, in-memory rate limits); docs: Compose refuses to scale with container_name | DEPLOY.md, rate_limit.py, docs D5; scale test PENDING | Keep | PENDING | False positive (intentional) | None |
| DL3042 pip cache | (lint) | False positive | Hadolint 2.12 and 2.15.1 report DL3042 only after deleting `ENV PIP_NO_CACHE_DIR=1`; in container `pip cache dir` = "cache is disabled", no /root/.cache/pip | Flag added anyway in C/D (explicit, zero cost) | hadolint, inside_check | False positive | None |
| DL3008 apt pinning | (lint) | Accepted risk | Debian drops superseded versions from the mirror, so pins break builds at the next security update; `playwright install --with-deps` adds 105 unpinned packages (base 105 -> 210 dpkg packages, measured), so pinning one package gives no reproducibility | Reproducibility from base digest instead; `# hadolint ignore=DL3008` with reason | hadolint clean | Accepted risk | apt packages can change between builds |
