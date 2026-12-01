# Docker architecture experiment: progress log

Branch: `experiment/docker-architecture` (created from `ci/auto-deploy` @ baef92c, tree clean).
Source commit under test: baef92c (all candidates build this same commit).
Production files (`Dockerfile`, `docker-compose.yml`, `deploy/`, `.github/`) are NOT modified.
Everything here is local. No SSH, no push, no production data or secrets.

## Current phase

**All phases done (2026-12-01).** Final report: `evaluation.md`. Proposed production changes:
`proposed/` (not applied; needs approval). Selected: C, hardened two-stage.

## Phase plan

| Phase | Scope | Status |
|---|---|---|
| P00 | Codebase inspection | done |
| P01 | Environment inspection | done (Docker access via temporary ACL from 2026-11-30) |
| P02 | Candidate definitions + methodology + pre-registered scoring | done |
| P03 | Baseline B: build, scan, test, benchmark (unchanged Dockerfile) | done |
| P04 | Audit findings (12): investigate each | done (evaluation.md N) |
| P05 | Candidates A, C, D, E: implement, build, validate | done |
| P06 | Hardening experiments (read-only fs, caps, pids, init, sandbox, logging) | done |
| P07 | Security scans for all candidates | done |
| P08 | Build + runtime benchmarks | done (dependency-change builds n=1) |
| P09 | Optimisation round | done (6 changes, 1 rejected) |
| P10 | MCDA + sensitivity | done |
| P11 | Deployment/rollback/persistence validation (local) + proposed prod diff | done |
| P12 | Final report (`evaluation.md`) | done |

## Completed (with evidence)

- P00: read Dockerfile, compose, .dockerignore, .gitignore, .env.example, deploy/remote-deploy.sh,
  3 workflows, DEPLOY.md, settings, secrets, DB, backup, pipeline, wikipedia/search services,
  frontend mount, rate limit, auth cookies. Findings in "P00 facts" below.
- Host test baseline (no Docker): backend `pytest -q` 299 passed (91 s);
  frontend typecheck/lint/format:check clean, vitest 31 passed. Host Node is v26.13.1
  (image uses Node 22), host Python 3.12.16.

- P02 (no Docker needed): candidate Dockerfiles A/B/C/D/E, compose files (`compose.app.yml` =
  production semantics for B, `compose.hardening.yml` overlay for A/C/D, `separate-services/` for E),
  per-Dockerfile `.dockerignore` (root copy + `experiments/`), `scoring-rules.md` pre-registered
  before any measurement, scripts (`build.sh`, `validate.sh`, `security-scan.sh`, `benchmark.sh`,
  `cleanup.sh`, `functional_check.py`, `inside_check.py`, `loadgen.py`, `cgstat.py`, `seed.py`).
- Base digests resolved from Docker Hub 2026-11-30: node:22-bookworm-slim sha256:be979e55…,
  python:3.12-slim-bookworm sha256:44cf1793…, nginx-unprivileged:stable-alpine sha256:f5116ed4…;
  Trivy 0.76.2 sha256:8f6bb947…, Hadolint v2.15.1 sha256:32dac941…. Node in node:22 image = 22.23.5
  (A downloads the same release, sha256 c5411810… from nodejs.org SHASUMS256.txt; GPG sig not verified).
- Harness self-test against host uvicorn (temp DB, dummy secrets via env): functional_check 28/28,
  re-run 27/27. Two harness assumptions corrected (not app bugs): refresh has a 30 s rotation grace
  (`ROTATION_GRACE`), admin-created users must change password first (`must_change_password`).

## Blockers / failed tasks

- 2026-11-30: `docker` socket permission denied (user not in `docker` group; sudo needs a password).
  User chose temporary ACL: `sudo setfacl -m u:praveen:rw /var/run/docker.sock`. Waiting.
- Host memory pressure at start: 14 GiB RAM, 11 GiB used, swap 4.0/4.0 GiB used, 3.2 GiB available.
  Benchmarks must record free memory/swap at run time.
- Tools missing on host: buildx, Trivy, Hadolint, Scout, Syft, k6, hyperfine.
  Decision (user): run Trivy and Hadolint as digest-pinned containers; load test with a Python script.

## P00 facts (from code, not docs)

- Build: stage 1 `node:22-bookworm-slim` runs `npm ci` + `npm run build` as **root**.
  Stage 2 `python:3.12-slim-bookworm`: apt `libatomic1`, `pip install` as **root** into system
  site-packages, `playwright install --with-deps chromium` as root, then `useradd` uid 10001.
- App code, deps and browsers are root-owned (COPY default 0:0); runtime user `verifylens` (10001)
  owns only `/data`, `/backups`, and its home dir.
- One uvicorn process, no `--workers`: SQLite single writer + in-memory rate limiters
  (`app/api/rate_limit.py`). Fixed `container_name: verifylens` is relied on by
  `deploy/remote-deploy.sh` (`CONTAINER=verifylens`).
- Runtime writes: SQLite DB + WAL under `/data` (DATABASE_PATH), backups to `/backups`
  (BACKUP_DIR), pipeline scratch via `tempfile.TemporaryDirectory()` (=/tmp),
  Chromium profile (Playwright default: /tmp). `PYTHONDONTWRITEBYTECODE=1` so no .pyc writes.
- Chromium launched with Playwright defaults (`chromium_sandbox=False`, so `--no-sandbox`).
  Only navigates to `https://en.wikipedia.org` (hard-coded in `wikipedia_service.scrape_article`).
- Secrets: pydantic-settings reads env, then `.env`, then `/run/secrets/<name>` (Compose file secrets).
  `validate_secrets()` refuses start without a >=32 char JWT secret.
- Health: image `HEALTHCHECK` hits `/api/v1/health`; Compose defines none; deploy script waits on
  `.State.Health.Status`.
- Rollback: deploy tags running image `verifylens:previous`, builds `verifylens:latest`,
  fingerprint-compares, recreates; on unhealthy retags previous -> latest and recreates.
  Cleanup: `docker image prune -f` (all dangling images on the host).
- `docker compose build` in deploy has no `--pull`: base images are NOT refreshed by deploys
  (relevant to the mutable-tag/digest findings).
- Proxy trust: uvicorn `--proxy-headers`, `FORWARDED_ALLOW_IPS` (image default 127.0.0.1;
  VM .env sets 172.18.0.1 per project notes; compose network subnet is not pinned).
- Refresh cookie: path `/api/v1/auth`, HttpOnly, SameSite=Strict, CSRF via `X-Requested-With: verifylens`.

## Measurements

(raw files in `results/`; summaries added per phase)

### P01 environment (Docker part, 2026-11-30)

Docker 29.1.3 (Ubuntu pkg), Compose 2.40.3, no buildx plugin: Compose builds with the engine's
built-in BuildKit (verified in logs). containerd snapshotter (overlayfs), cgroup v2 + systemd,
seccomp + AppArmor on, rootful, json-file logging, no daemon.json. 16 CPUs, 14.8 GiB.
Pre-existing, untouched: container `verifylens-local-test` (running, port 8001, idle ~0.2 % CPU,
45 MiB), container `verifylens` (Created), images verifylens:latest/local-test, 2 volumes, 25 build
cache entries. Cached `python:3.12-slim-bookworm` and `node:22-bookworm-slim` = exactly the pinned
digests, so B (tags) and C/D/E (digests) build from identical bases.

### P03 baseline B (unchanged Dockerfile, production compose semantics)

- Cold build (`--no-cache`, bases local): 444.5 s. Deps RUN 331 s = apt update 10 s, pip ~92 s,
  Playwright apt deps 49 s download + ~14 s install, **full Chrome for Testing 106 s + Chrome
  Headless Shell 51 s + FFmpeg 3 s**; npm ci 32 s; vite build 6.6 s; layer export 105 s.
  Network ~2 MB/s, so cold builds are download-dominated.
- Image: 2.07 GB unpacked / 582 MB compressed, 12 layers, 210 dpkg packages.
  /ms-playwright: chromium 414 MB + headless shell 282 MB + ffmpeg 5 MB; site-packages 294 MB.
- Hadolint v2.15.1: DL3008, DL3066 (non-numeric USER, info), DL3025 (shell-form HEALTHCHECK).
  **No DL3042.** Removing `ENV PIP_NO_CACHE_DIR=1` makes DL3042 appear (also on v2.12.0).
- Trivy 0.76.2, DB 2026-11-30T13:07Z: 621 vulns (C4 / H146 / M251 / L190 / U30), fixable H6 M10 L1,
  0 secrets. Fixable HIGH all Debian base pkgs (libpam* CVE-2025-6020, zlib1g, libzstd1).
  4 CRITICAL, none fixable (zlib will_not_fix, sqlite/glib/libxml2 affected/deferred).
  Python: only pip 25.0.1 (M/L). Trivy config: 0 misconfig. Trivy fs: requirements 0, npm (incl dev) 0.
- Validation: functional 31/31, after replacement 28/28 (records + backups persisted), ready 2.8 s,
  healthy 5.6 s (Docker default 5 s start interval), stop 0.6 s exit 0.
  In container: uid 10001, CapEff 0, NoNewPrivs 1, seccomp filter; WAL OK; Chromium OK
  (159.0.8154.6); live Wikipedia OK; pipeline w/ fake Gemini OK; backup OK; pip cache disabled.
  Runtime user cannot write code/deps/browsers. **Root via `docker exec -u 0` can write
  /app/backend/app, site-packages, /ms-playwright, /etc.** Chromium sandbox fails (default seccomp).
- **Zombie leak (new finding):** 2 `chrome-headless` zombies (ppid 1 = uvicorn) per `/search`
  call (0 -> 2 -> 4 -> 6 over 3 searches). Never reaped until restart.

### P05 candidates A, C, D, E (first builds; hardening overlay on all four)

| | A single | C 2-stage | D 3-stage | E fe+be |
|---|---|---|---|---|
| Cold build rep1 (s) | 496.6 | 394.1 | 547.6 | 544.9 (incl 27 s nginx pull) |
| Unpacked / compressed | 2.10 GB / 587 MB | 2.09 GB / 586 MB | 2.09 GB / 586 MB | 2.09 GB + 92 MB / 585 + 26 MB |
| Layers | 12 | 12 | 12 | 11 + 11 |
| Functional (1st / after replace) | 31/31, 28/28 | 31/31, 28/28 | 31/31 (29/29 rerun), 28/28 | 31/31, 28/28 |
| Healthy (s) | 5.82 | 5.78 | 5.73 / 5.69 | 5.67 (backend) |
| Zombies after Chromium runs | 0 | 0 | 0 | 0 |
| Root `docker exec -u 0` write | denied (RO) | denied (RO) | denied (RO) | denied (RO) |

- All run with read-only rootfs + `/tmp` tmpfs only (home dir read-only is fine for Chromium),
  `cap_drop: ALL` (CapBnd 0), no-new-privileges, init (docker-init PID 1), pids 512, 2 CPUs,
  `local` log driver. Chromium, live Wikipedia, fake-Gemini pipeline, WAL, backup all OK.
- Stop exit 143 on A/C/D/E vs 0 on B: uvicorn re-raises SIGTERM after graceful shutdown
  (`uvicorn/server.py:349`); as PID 1 the kernel ignores it (0), under docker-init it ends the
  process (143). Logs show "Application shutdown complete" in both. Not a defect.
- **D finding:** BuildKit `COPY --from` kept the source owner (uid 10002) for all files under
  /opt/venv and /ms-playwright, so root then executed a non-root-owned `playwright install-deps`.
  Fixed with `COPY --from=... --chown=0:0` (verified: 0 non-root files). Contradicts my reading of
  the docs (D9), so the empirical result wins.
- Hadolint after DL3066/DL3025 fixes: A 0, C 1, D 2, E-backend 0, E-frontend 1 (all remaining are
  DL3066 info on build-stage users `node`/`builder`, no runtime effect, accepted).
- Trivy: A, C, D, E-backend identical to B (621; fixable H6). **E-frontend (nginx-unprivileged
  stable-alpine, nginx 1.30.6, Alpine 3.24.2): 97, all fixable, C5 H21** (nginx->1.30.7, brotli,
  musl, zlib, libxml2, curl). E adds a second internet-facing patch surface.
- dpkg packages: 210 in every Debian image; nginx image 70 apk packages.

### Build matrix (P08, running)

- Incremental builds, 5 reps each (median s): no-change A 1.6 B 3.6 C 1.8 D 1.9 E 2.6;
  frontend-only A **77.9** (62.6-115.0) B 10.6 C 8.6 D 9.2 E 9.9; backend-only A 3.7 B 2.7 C 2.2 D 2.2 E 2.8.
- Deviation: cold builds 3 reps, dependency-change builds reduced from 2 reps to **1** (each ~7-10 min,
  download-dominated at ~2 MB/s; same network-bound step as a cold build, whose spread is measured).
  Driver restarted as `scripts/build-matrix-rest.sh` (the first driver was stopped between builds).
- **Failed tasks (2026-11-30 ~22:30-22:40): network outage.** a-cold-3 failed on DNS
  (`EAI_AGAIN cdn.playwright.dev`); all 14 later builds failed at `resolve image config for
  docker/dockerfile:1` ("failed to authorize": no Docker Hub). Archived in
  `results/build/outage-2026-11-30/`, re-run by `scripts/build-matrix-rerun.sh`. Images untouched.
- **New finding:** `# syntax=docker/dockerfile:1` (production Dockerfile too) makes every build,
  even a no-change one, contact Docker Hub. Hub or DNS outage = deploy build fails. To test: build
  without the directive (built-in frontend). Offline behaviour of digest-pinned FROM: not testable
  without sudo (cannot cut the builder's network), unverified.
- Harness fix: `bc` prints `.39` for sub-second values (invalid JSON); now formatted with awk.
- **Build matrix complete** (`results/build/summary.{json,csv}`): cold median s [min-max]:
  A 474 [438-497], B 445 [369-509], C 398 [394-1555*], D 457 [333-548], E 523 [387-545].
  *C rep2: deps step 1443 s during the pre-outage slowdown. Non-network share of cold builds:
  B 72, D 72, C 77, E 124, A 175 s. Dependency change (n=1): A 378, B 321, C 345, D 325, E 336.
  Cold/dependency differences are inside network spread: tie under the pre-registered rule.
  warm rep 6 excluded from "no change" (it re-exported the original image after dep builds, 32-67 s).

### Runtime benchmarks (P08, results/bench/summary.{json,csv})

Budget 2 CPU / 2 GiB (E split), fresh container, 200 seeded records, mix: health, index, JS asset,
/auth/me, /history?limit=50, /history/stats. c8 x5, c1 x3, c32 x3, 20 s each after 5 s warm-up.
Host during runs: ~4.7-4.9 GB available, swap full (4.0 GB).

| | idle anon MB | c8 rps med [min-max] | c8 p50 / p95 ms | c32 p95 | errors | Chromium run peak MB / pids |
|---|---|---|---|---|---|---|
| A | 81.4 | 243.3 [239.5-244.1] | 20.6 / 116.3 | 449.8 | 0 | 770 / 143 |
| B | 81.3 | 240.6 [240.1-243.6] | 20.4 / 118.6 | 452.4 | 0 | 783 / 150 |
| C | 81.4 | 242.4 [241.0-244.2] | 20.7 / 115.5 | 445.9 | 0 | 770 / 136 |
| D | 81.4 | 241.8 [239.6-244.7] | 20.3 / 116.9 | 451.6 | 0 | 782 / 139 |
| E | 91.9 | 295.3 [288.9-299.4] | 12.3 / 103.4 | 411.8 | 0 | 699 / 159 |

A-D identical within spread (same runtime). E faster only because nginx serves 2 of 6 request
types (static); real traffic is mostly API + cached assets. Idle memory.current differences were page
cache (C: file 33.7 vs B 20.8 MB, anon equal, shmem 0) -> scoring uses anon (scoring-rules change 1).

### Resource limits (results/profile)

- CPU sweep on C (controlled offline Chromium render of a saved article, 5 runs; API c8 10 s):
  0.5 CPU 1.69 s / 100 rps; 1 CPU 0.88 s / 186 rps; 1.5 CPU 0.63 s / 226 rps; 2 CPU 0.58 s / 229 rps;
  unlimited 0.61 s / 228 rps. Saturates at ~1.5-2: `cpus: 2` costs nothing measurable. On a 2-vCPU VM
  it is a no-op; on a larger VM it protects Caddy/sshd/dockerd. VM vCPU count unverified.
- 3 parallel Chromium renders at 2 CPU: peak 290 pids, 722 MB anon, 941 MB memory.current;
  -> `pids_limit: 512` ~5 browsers; the existing 2 GiB memory limit binds first (~6-8 browsers).

### Chromium sandbox (non-root, cap_drop ALL, RO rootfs)

Fails with Docker default seccomp ("sandboxing failed"), with Playwright's seccomp profile (zygote:
namespace creation fails) and even with AppArmor unconfined. Host `kernel.apparmor_restrict_unprivileged_userns=1`
(Ubuntu default) blocks unprivileged user namespaces. Enabling it needs a host AppArmor change plus a
wider seccomp profile for the whole container: accepted risk (Chromium only loads en.wikipedia.org).

### Optimisation 1: headless shell only

Headless launches run `chromium_headless_shell-1255/.../chrome-headless-shell` (verified via
/proc/*/exe); full Chrome (414 MB) is unused. `--only-shell` (Playwright 1.65) applied to A, C, D,
E-backend. Pre-optimisation state committed locally: b5c3a6d.

### Reverse-proxy trust (results/proxy-trust.txt)

- Image default FORWARDED_ALLOW_IPS=127.0.0.1: XFF ignored, every client = bridge gateway.
- Gateway trusted (production style): client = rightmost untrusted XFF entry; left spoof ignored.
- E needs both nginx IP and gateway trusted plus fixed container IPs; works the same.
- Bridge subnets differ by creation order (vlx-b 172.20, c .21, a .22, d .23). Production
  hard-codes 172.18.0.1: a recreated network with another subnet silently disables XFF trust
  (all users share one login rate-limit bucket). Fix: pin the subnet in compose.

## Decisions

(added per phase, with evidence)

## Remaining risks

(added per phase)

## Commands

(key commands per phase; full scripts in `scripts/`)


## Late results (2026-12-01)

- Opt 1 `--only-shell`: 2.09 -> 1.46 GB, 586 -> 389 MB on A/C/D/E-backend; all validations pass
  (results/validate-opt1). Opt 2 no `# syntax` line: builds work with the built-in frontend
  (A heredoc step rebuilt uncached OK). Vulns unchanged after optimisation (same DB).
- Scale: `docker compose up --scale app=2` with container_name -> exit 1, nothing started.
- In-flight stop: grace 1 s -> client drop, record PENDING forever; grace 30 s -> request finished
  (422), record ERROR, stop 1.7 s.
- Start-up x5: A-D ready 2.31-2.36 s, healthy 5.49 s; E ready 5.98 s, whole stack healthy 11.05 s.
- Deploy sim (results/deploy-sim.jsonl): Compose recreates on every rebuild (new image ID) even when
  the script decides "unchanged" -> ~2.2 s of failed probes; re-tagging the running image fixes it
  (0 failed probes, 3.6 s). Code change 10.8 s, ~2.2 s outage. Broken release rolled back to the
  last good image (5.8 s outage). Label-scoped prune removed only the 7 experiment images.
- Subnet pin on an existing compose network: Compose 2.40.3 recreated it in one `up -d`, healthy.
- MCDA: C 93.6, D 93.1, A 90.1, E 81.6, B 71.6; C first in all 6 weight sets; extra scenarios keep C.
- Proposed files validated locally (31/31, all in-container checks, label = commit).
- Harness note: the in-container backup check opens the backup read-only, which leaves -wal/-shm
  files next to it; `scripts.backup_db` alone writes only the .db (0600). Not an app issue.
- Local commit b5c3a6d holds the pre-optimisation snapshot (not pushed).

## Requirements traceability

| Requirement | Implementation | Evidence | Status |
|---|---|---|---|
| 12 audit/lint findings | evaluation.md N | results/security, validate, profile, reliability | done, each classified |
| 5 candidates evaluated | Dockerfiles A-E | results/build, validate, bench, security | done |
| Non-root build ops | npm as node; wheels-only pip; D builder user | Dockerfiles, hadolint | done (C selected) |
| Build/runtime user separation | D only (builder 10002) | D chown finding | evaluated, not adopted (tie) |
| Runtime immutability | read_only + /tmp tmpfs | write probes, root-exec | done |
| Capability drop / no-new-privs | cap_drop ALL | CapBnd 0 | done |
| Process limits | pids_limit 512 | concurrency3.stats.json | done |
| Chromium sandbox | tested 3 variants | sandbox results | accepted risk |
| Reverse-proxy trust | subnet pin | proxy-trust.txt, pinned network test | proposed |
| Secret file permissions | DEPLOY.md chown/chmod already correct | docs D4; local 0444 only | partly verified |
| Vulnerability scanning | Trivy image/fs/config, Hadolint | results/security | done; CI proposal |
| SBOM | CycloneDX via Trivy | sbom-vlx_verifylens_c.cdx.json | done |
| Graceful shutdown | init, stop_grace_period 30s | graceful.txt | done (app PENDING gap remains) |
| Immutable release id | revision label | proposed run inspect | done |
| Safe image cleanup | label-scoped prune | deploy-sim prune test | done |
| Deploy + rollback verification | deploy-sim.sh | deploy-sim.jsonl | done locally |
| Functional regression | host tests + container checks | 299 + 31 host; 31/28 per candidate | done |
| Benchmarks with raw data | build + bench summaries CSV/JSON | results/build, results/bench | done |
| MCDA + sensitivity | scripts/mcda.py | results/mcda.json, mcda-sensitivity-extra.txt | done |
| Production unchanged | nothing outside experiments/ edited | `git status` | done |

## Definition of done

1 audit findings: done. 2 five candidates: done. 3 security improvements tested: done.
4 functional regression: done. 5 real containers: done. 6 benchmarks + raw data: done.
7 scans: done. 8 MCDA + sensitivity: done. 9 selected passes all gates: done (C).
10 deploy/rollback/persistence locally: done. 11 limitations documented: evaluation.md L, J.
12 report + proposed changes: evaluation.md, proposed/.

## Remaining risks

6 fixable HIGH in Debian base until a digest bump; 4 unfixable CRITICAL (low relevance); Chromium
sandbox off; searches > 30 s killed by a deploy stay PENDING; VM facts unverified (Compose version,
daemon.json, vCPUs, subnet, Caddy X-Forwarded-For); Dependabot digest PRs unverified.

## Cleanup

Experiment containers are stopped. Images (vlx/*), 14 vlx volumes and the scanner images remain for
inspection; `scripts/cleanup.sh --volumes` removes exactly those. Disk: 44 GB used at start, 101 GB
after (342 GB free). Most of the growth is BuildKit cache (2.46 GB before, 54.9 GB after, ~100 builds).
Build cache has no per-project filter: `docker builder prune` would also drop the 2.46 GB that existed
before the experiment, so it is left to the user.

## 2026-12-01: VM facts (run by the user on the VM; I did not connect)

| Fact | Value | Effect |
|---|---|---|
| Docker Compose | v5.8.0 (tested locally with 2.40.3) | compose keys used are long-standing spec keys; run `docker compose config -q` on the VM before deploying |
| vCPUs | 2 | `cpus` changed 2 -> 1.5 in proposed/docker-compose.yml, to leave CPU for Caddy/sshd/dockerd |
| Memory | 3855 MB, no swap | 2 GB container limit fits (unchanged from production) |
| Network | verifylens_default 172.18.0.0/16, gateway 172.18.0.1 | matches the pinned subnet; no change |
| Container | `verifylens` Up, healthy | production image already runs as uid 10001, so secret/backup ownership needs no change |

## 2026-12-01: proposed files re-validated at cpus 1.5

Fresh volume, local override (names, port 18020, subnet 172.31.251.0/24, test secrets).
Healthy 5.55 s; functional 31/31, after replacement 28/28 (record + backup kept); in-container
checks all pass except chromium_sandbox (accepted risk); zombies 0; CapBnd 0; root `docker exec`
cannot write code, venv, browsers or /etc; NanoCpus 1.5e9; stop 0.32 s, exit 143 (SIGTERM under init).
Evidence: results/validate-proposed-cpu1.5/.
Note: functional checks are 31 on a fresh DB and 29 when the test user already exists (the two
first-login checks are skipped), which is why some reruns show 29.
