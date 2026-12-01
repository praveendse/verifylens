# VerifyLens Docker architecture evaluation

Branch `experiment/docker-architecture`, app source commit baef92c, 2026-11-30 to 2026-12-01.
All work local. Production Dockerfile, compose file, deploy script, workflows, VM, database and
secrets were not touched. Raw data: `results/`. Running log: `PROGRESS.md`. Rules: `scoring-rules.md`.

## A. Executive summary

- **Investigated:** five Docker architectures (single stage, current two stage, hardened two stage,
  hardened three stage, separate frontend and backend containers), the 12 audit and lint findings,
  and 14 extra hardening topics. Each candidate was built, scanned, run and tested as a real container.
- **Winner: C, the hardened two-stage build.** It is the current architecture plus measured hardening.
  It ranks first under all six weight sets (93.6 points vs D 93.1, A 90.1, E 81.6, current B 71.6).
- **Why:** C and D are equally secure and fast; C is simpler (tie rule). A rebuilds the UI 8x slower.
  E adds a second image with 97 fixable vulnerabilities (5 critical), doubles start-up time and needs
  a new deploy script, for a speed gain users would not notice.
- **Should production change?** The architecture should stay as it is. The configuration should
  change: the evidence supports the hardening, which fixes real defects found here:
  a zombie-process leak (2 per search), a writable filesystem that root can modify, a deploy
  "no restart" path that still restarts, a build that fails when Docker Hub is down, 630 MB of
  unused browser files, and a proxy setting that can go stale silently.
- **Result of the change:** image 2.07 GB to 1.46 GB (-30 %), compressed 582 to 389 MB (-33 %),
  same speed, same vulnerability count (6 fixable HIGH, all in Debian base packages).
- **Audit:** of 12 findings, 6 confirmed and fixed, 3 false positive (DL3042, Compose health check,
  container_name), 1 already addressed (service labels), 1 accepted risk (DL3008), 1 partly accepted
  (`latest` tag: kept for rollback, revision label added). The audit score was not the goal.

## B. Existing architecture (B)

```mermaid
flowchart LR
  U[Browser] -->|HTTPS| CD[Caddy on VM]
  CD -->|127.0.0.1:8000| APP
  subgraph APP[container verifylens, uid 10001]
    UV[uvicorn, 1 process] --> FA[FastAPI]
    UV --> SPA[React build]
    FA --> PW[Playwright, Chromium]
    FA --> DB[(SQLite WAL /data)]
    FA --> BK[(/backups)]
  end
  PW --> WP[Wikipedia]
  FA --> GM[Gemini]
```

How it works (from code): stage 1 builds the React app with Node 22; stage 2 (Python 3.12, Debian 12)
installs packages, Chromium and its libraries, copies code and UI. FastAPI serves UI and API on one
origin. One uvicorn process because SQLite has one writer and rate limits live in memory. Root is
needed for apt (Chromium's libraries) and `useradd`; at runtime only `/data`, `/backups`, `/tmp` need
writes. Secrets are Compose file secrets read from `/run/secrets`. Data lives in a named volume plus a
backup bind mount. Caddy on the host reaches the container through the published loopback port, so
the app sees the bridge gateway as the client and trusts X-Forwarded-For only from
`FORWARDED_ALLOW_IPS`. Deploys: GitHub Actions SSHes in, `remote-deploy.sh` builds, compares an image
fingerprint, recreates, waits for Docker's health status and rolls back to `verifylens:previous`.

Strengths (verified): non-root runtime with no capabilities, code and packages read-only for that
user, loopback-only port, `no-new-privileges`, no secrets in the image (Trivy: 0), working health
check and rollback, deliberate single replica.

Weaknesses (verified): see section E ("B" column) and the "Extra" rows of section N.

## C. Methodology

- **Hardware:** i7-13620H (10 cores / 16 threads), 14.8 GiB RAM, 4 GiB swap (full during all runs),
  Ubuntu 26.04, kernel 7.0. Docker 29.1.3 (containerd image store, cgroup v2, seccomp and AppArmor),
  Compose 2.40.3 with built-in BuildKit.
- **Kept the same:** commit, base image digests (B's cached tags resolved to the same digests),
  Python 3.12.16, Node 22.23.5, pinned packages, dummy secrets, synthetic data (200 records), load mix,
  2 CPU / 2 GiB per candidate (E split 1.5 + 0.5 CPU), one candidate at a time, one frozen Trivy DB
  (2026-11-30 13:07 UTC).
- **Not controlled:** download speed (~2 MB/s; a 10 min outage hit the run, failed builds were
  repeated), desktop load, Wikipedia latency (used only in functional checks).
- **Tools:** BuildKit step logs, cgroup v2 counters, a Python load generator (`scripts/loadgen.py`),
  Hadolint 2.15.1, Trivy 0.76.2 (image, config, dependency, secret, SBOM), all as digest-pinned containers.
- **Repetitions:** incremental builds 5, cold builds 3, dependency change 1 (download-bound, ~6 min
  each), load runs 5 (c=8) and 3 (c=1, c=32), start-up 5, Chromium renders 5 per CPU level.
- **Scoring:** rules written before any measurement; two clarifications after results are listed in
  `scoring-rules.md` with their effect.

## D. Architecture designs

```mermaid
flowchart TB
  subgraph A[A single stage]
    a1[python base] --> a2[apt, venv, Chromium] --> a3[fetch Node, build UI, delete Node] --> a4[code]
  end
  subgraph C[C hardened two stage, selected]
    c1[node stage: build UI as node] --> c4
    c2[python base by digest] --> c3[apt, wheels-only venv, headless shell] --> c4[code + UI, uid 10001]
  end
  subgraph D[D three stage]
    d1[node stage] --> d4
    d2[deps stage: venv + browser as builder] --> d3[runtime: copy as root, apt libs] --> d4[code + UI]
  end
  subgraph E[E two containers]
    e1[nginx: UI + /api proxy] --> e2[backend: API + Chromium]
  end
```

B is the current Dockerfile unchanged. A, C, D and E share one runtime hardening: read-only root
filesystem with a 256 MB `/tmp`, all capabilities dropped, `no-new-privileges`, init process, pids,
CPU and memory limits, rotated logs, 30 s stop grace period.

## E. Security assessment

| Control | B (current) | C (selected) | Evidence |
|---|---|---|---|
| npm install and build | root | `node` user | Dockerfiles |
| pip install | root, source builds allowed | root, wheels only, so no package code runs | `--only-binary=:all:` build passed |
| Base images | tags; deploy never pulls, so neither reproducible nor refreshed | digests + Dependabot proposal | `remote-deploy.sh` has no `--pull` |
| Runtime user | 10001, CapEff 0 | 10001 numeric, CapBnd 0 | inside.json |
| Root inside container (`docker exec -u 0`) | can modify code, packages, Chromium, `/etc` | read-only file system | root-exec.txt |
| Writable paths | /data /backups /tmp /var/tmp /dev/shm home | /data /backups /tmp /dev/shm | write probes |
| Zombie processes | 2 per search, never reaped | 0 (`init`) | zombies.py around 3 `/search` calls |
| pids / CPU limits | none | 512 / 2 | cgroup profile |
| Logs | json-file, no rotation | local, 10 MB x 5 | docker info, docs |
| Chromium sandbox | off (Playwright default) | off, accepted risk | 3 seccomp/AppArmor variants all fail |
| Secrets in image | none | none | Trivy secret scan |
| Vulnerabilities | 621: C4 H146 M251 L190 U30; fixable H6 M10 L1 | identical | Trivy, same DB |

Vulnerabilities do not separate A to D (same packages). Fixable HIGH are libpam (CVE-2025-6020), zlib1g
and libzstd1 in the Debian base. The 4 CRITICAL have no fix (zlib will_not_fix, sqlite, glib, libxml2);
the SQLite one needs attacker-written SQL, which the app never runs. Python dependencies: only `pip`
itself (medium). npm lockfile including dev tools: 0. E's nginx image adds 97, all fixable (nginx
1.30.6 critical, musl, zlib, libxml2, curl).

Secret files: Compose ignores `uid/gid/mode` for `file:` secrets (bind mount, host permissions apply).
DEPLOY.md already sets `chown 10001` + `chmod 400`, which is correct. Locally the dummy secrets had to
be 0444 (no sudo to chown), so the 0400/uid 10001 combination itself was not exercised.

## F. Results (medians; raw: `results/build/summary.csv`, `results/bench/summary.csv`)

| Metric | A | B | C | D | E |
|---|---|---|---|---|---|
| Image disk / compressed (after opt.) | 1.46 GB / 390 MB | 2.07 GB / 582 MB | 1.46 GB / 389 MB | 1.46 GB / 389 MB | 1.46 GB + 92 MB / 388 + 26 MB |
| Layers | 12 | 12 | 12 | 12 | 11 + 11 |
| Cold build s [min-max], n=3 | 474 [438-497] | 445 [369-509] | 398 [394-1555*] | 457 [333-548] | 523 [387-545] |
| Non-download part of cold build s | 175 | 72 | 77 | 72 | 124 |
| Dependency change s, n=1 | 378 | 321 | 345 | 325 | 336 |
| Frontend change s, n=5 | **77.9** | 10.6 | 8.6 | 9.2 | 9.9 |
| Backend change s, n=5 | 3.7 | 2.7 | 2.2 | 2.2 | 2.8 |
| No change s, n=5 | 1.6 | 3.6 | 1.8 | 1.9 | 2.6 |
| Ready / healthy s, n=5 | 2.34 / 5.49 | 2.31 / 5.49 | 2.33 / 5.49 | 2.36 / 5.49 | 5.98 / 11.05 (stack) |
| req/s c=8 [min-max], n=5 | 243 [240-244] | 241 [240-244] | 242 [241-244] | 242 [240-245] | 295 [289-299] |
| p50 / p95 ms c=8 | 20.6 / 116 | 20.4 / 119 | 20.7 / 116 | 20.3 / 117 | 12.3 / 103 |
| p95 ms c=32 | 450 | 452 | 446 | 452 | 412 |
| Errors (all runs) | 0 | 0 | 0 | 0 | 0 |
| Process memory idle / loaded MB | 81 / 114 | 81 / 115 | 81 / 115 | 81 / 114 | 92 / 126 |
| Functional checks | 31/31, 28/28 | 31/31, 28/28 | 31/31, 28/28 | 31/31, 28/28 | 31/31, 28/28 |

Build and runtime numbers were measured before optimisation 1 (smaller image), except the size row.
*C's 1555 s run hit the network slowdown before the outage. Cold and dependency builds are download
bound; their differences are inside the spread. E is faster only because nginx serves the two static
request types in the mix; for real use (a few users, cached assets, searches taking seconds) 13 ms of
p95 is not noticeable.

## G. Optimisation results

| # | Problem | Change | Measured effect | Trade-off |
|---|---|---|---|---|
| 1 | Full Chrome (414 MB) installed, never run (headless runs `chrome-headless-shell`, checked in /proc) | `playwright install --only-shell` | 2.09 to 1.46 GB, 586 to 389 MB, all checks pass | `HEADLESS=false` would need full Chrome (not usable in a server container anyway) |
| 2 | `# syntax=docker/dockerfile:1` fetches the frontend from Docker Hub on every build; during the outage even no-change builds failed | remove the line (built-in frontend supports heredoc and `--mount`) | no Hub frontend lookup; A's heredoc step rebuilt and worked; no-change build A 1.0 s, C 1.3 s (single runs) | none found |
| 3 | D's `COPY --from` kept builder uid 10002, so root ran a non-root-owned file | `--chown=0:0` | 0 non-root files | none |
| 4 | Lint: non-numeric USER, shell-form HEALTHCHECK | `USER 10001:10001`, exec form | Hadolint clean on runtime stages | none |
| 5 | Deploy "unchanged" path still recreated (new image ID every build) | re-tag running image before `up -d` | 0 failed probes, no restart, deploy 10.4 to 3.6 s | none |
| 6 | Revision label would change the fingerprint every commit | fingerprint without labels | same-content deploys skip restart | running label shows last content-changing commit |
| rejected | 6 fixable HIGH in Debian base | `apt-get upgrade` in the image | not done: a dependency change outside scope; Dependabot digest bumps deliver the same fixes reproducibly | deferred |

## H. Decision matrix (`results/mcda.json`)

Gates G1 to G9: all five pass (B passes too; its weaknesses are scored, not gated).

| Candidate | Security | Reliability | Maint. | Runtime | Build | Image | Baseline | Security | Performance | Maint. | Resource | Equal |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **C** | 88.0 | 100 | 91.6 | 90.4 | 100 | 100 | **93.6** | **92.7** | **93.8** | **93.6** | **93.8** | **95.0** |
| D | 88.0 | 100 | 88.5 | 90.0 | 100 | 100 | 93.1 | 92.4 | 93.3 | 92.5 | 93.3 | 94.4 |
| A | 88.0 | 100 | 87.8 | 90.3 | 71.3 | 100 | 90.1 | 90.9 | 89.1 | 90.8 | 91.8 | 89.6 |
| E | 78.8 | 87.5 | 55.9 | 96.9 | 100 | 82.2 | 81.6 | 80.8 | 86.1 | 75.1 | 82.3 | 83.5 |
| B | 38.0 | 90.0 | 90.0 | 89.3 | 94.4 | 79.4 | 71.6 | 63.7 | 77.0 | 76.7 | 75.5 | 80.2 |

Extra sensitivity (`results/mcda-sensitivity-extra.txt`): giving D 5 security points for downloading
the browser as a non-root user (not covered by the pre-registered items) makes D lead by 0.2 to 2.2
points: still a tie, so the simpler C stays. Removing the deploy-effort item that overlaps with
reliability raises E by 1 to 3.5 points: still fourth. Judgement inputs: E's deploy change
("small", not implemented) and E's debuggability (two log streams).

## I. Final decision

- **C wins** because it keeps everything that works today (one container, same deploy flow, same
  rollback) and adds hardening that was each measured to work with Chromium, SQLite and backups.
- **D rejected:** same security score, 16 more config lines, a longer cold build path (deps, then apt,
  in sequence), and a real ownership bug that needed a fix. Its extra benefit (non-root browser
  download) is small when pip is wheels-only.
- **A rejected:** every UI change re-downloads Node and reinstalls npm packages (78 s vs 9 s), and a
  non-root build needs `setpriv` inside one RUN.
- **E rejected:** extra internet-facing image (97 fixable vulnerabilities), twice the start-up time,
  two log streams, fixed IPs for proxy trust, a deploy script rewrite. Its speed gain is not needed.
- **Keep the current architecture?** Yes. Keep the two-stage design and replace its configuration.
  C minus B is the hardening, not a new architecture.

## J. Testing and verification

- Host: backend pytest **299 passed**; frontend typecheck, lint, format clean, vitest **31 passed**.
- Containers: every candidate 31/31 functional checks, then 28/28 after container replacement
  (health, UI, SPA fallback, JSON 404, traversal, login, refresh rotation and CSRF header, forced
  password change, RBAC 403s, history, search reaching the Gemini step and failing cleanly with a
  dummy key, persistence). In-container: identity and capabilities, write probes, SQLite WAL,
  Chromium, live Wikipedia scrape, full pipeline with a fake Gemini, backup, zombies, pip cache.
  The only failing in-container check is the Chromium sandbox probe (expected, see E).
- Proposed production files (`proposed/`), run locally with only names, port, subnet and paths
  overridden: 31/31, all in-container checks, revision label set, healthy in 5.5 s.
- Deploy simulation: first deploy, same-content redeploys, code change, broken release rolled back to
  the last good image, data intact.
- Scans: Hadolint, Trivy image, config, dependency, secret; CycloneDX SBOM (263 components for C,
  `results/security/sbom-vlx_verifylens_c.cdx.json`).
- **Not verified:** real Gemini calls (no test key used on purpose); behaviour on the VM (Compose and
  Docker versions, daemon.json, vCPU count, real network subnet, Caddy's X-Forwarded-For handling);
  secret files with 0400 owned by uid 10001; Dependabot digest PRs; offline builds with digest pins.

## K. Deployment integration plan (after approval)

Files ready in `proposed/` with diffs against production: `Dockerfile`, `docker-compose.yml`,
`remote-deploy.sh`, `dependabot.yml`, optional `security.yml`.

1. On the VM (read-only check): `docker network inspect verifylens_default -f '{{json .IPAM.Config}}'`.
   If it is not 172.18.0.0/16, put the real subnet in the proposed compose file. Also check
   `nproc` (if 1 vCPU, set `cpus: 1`) and `docker compose version`.
2. Take a backup: `docker compose exec -T app python -m scripts.backup_db`.
3. One commit with the files to `main` (plus `experiments/` in `.dockerignore` if this folder is
   merged). The workflow runs the checks, then the deploy. The network gets the pinned config; if
   that Compose version refuses, run `docker compose down && docker compose up -d` once (~10 s offline).
4. Check: container healthy, `docker inspect verifylens` shows ReadonlyRootfs true and the revision
   label = commit. Run one real search. Rollback: automatic on an unhealthy container; by hand,
   `git revert` the commit and push.
5. One-time cleanup of old unlabeled dangling images: `docker image prune -f` once, by hand.
6. Repeat on the VM: start-up and health time, one real search time and peak memory with Gemini,
   CPU limit against the VM's cores, deploy downtime.

## L. Limitations

- Laptop, not the VM: different CPU, full swap, desktop load. Absolute numbers will differ;
  comparisons between candidates are fair (same conditions, interleaved order).
- Download speed dominated cold builds; a network outage forced 15 rebuilds; dependency-change builds
  have one repetition.
- The load mix covers controlled endpoints only; searches with real Gemini were not measured.
- Chromium sandbox stays off (host user-namespace restriction); renderer exploits from Wikipedia
  content are unlikely but not impossible.
- A search running longer than the 30 s stop grace period during a deploy is killed and stays PENDING:
  the app has no clean-up for stale PENDING records (app change, out of scope).
- Debian 12 is oldstable; moving to Debian 13 would cut findings but is a dependency upgrade (deferred).

## M. Learning summary

1. **What was wrong?** The image ran as non-root, but the build ran package code as root and root
   inside the container could change everything. Chromium left zombie processes. Logs could grow
   forever. The image carried a 414 MB browser it never used. A deploy that changed nothing still
   restarted the app, and a Docker Hub outage could block deploys.
2. **What was tried?** One stage, the current two stages, a hardened two stages, three stages, and two
   containers, each built, write-tested, scanned, load-tested and deployed locally.
3. **What changed?** Digest-pinned bases, npm as a normal user, wheels-only pip, a read-only
   filesystem, no Linux capabilities, an init process, process and CPU limits, rotated logs, a
   headless-only browser, OCI labels, a pinned network, and three deploy-script fixes.
4. **Why is C better?** It closes real gaps without changing how VerifyLens is built or deployed.
   More stages or more containers did not add security here; they added work.
5. **Evidence:** the tables above, with raw files in `results/`.
6. **Concepts to learn:** least privilege (build vs runtime), immutable infrastructure (read-only
   root filesystem), PID 1 and zombie processes, Linux capabilities and seccomp, image digests vs
   tags, BuildKit layer caching, reverse-proxy trust and X-Forwarded-For, graceful shutdown (SIGTERM,
   grace periods), SBOMs and vulnerability triage (fixable vs affected vs will-not-fix), and
   pre-registered decision criteria.

## N. Production-readiness remediation table

| ID | Orig. severity | Actual applicability | Evidence | Proposed solution | Implemented change | Validation | Measured impact | Final status | Remaining risk |
|---|---|---|---|---|---|---|---|---|---|
| DPA-SUPPLY-101 `latest` tag | not given | Low: built on the VM, never pulled; the tag is a local pointer used by rollback | remote-deploy.sh uses `latest`/`previous` | keep tags; add revision label | revision label from `VCS_REF` | label = commit in proposed run | rollback unchanged | Accepted risk + mitigation | one rollback level |
| DPA-REL-102 Compose health check | not given | Not applicable | no `healthcheck:` in compose, containers still `healthy`; Compose docs: image check applies unless overridden | none | exec-form HEALTHCHECK (DL3025) | all candidates healthy in 5.5 s | none | False positive | none |
| DPA-SUPPLY-003 Node digest | not given | Confirmed | tag only; deploy never pulls | digest pin + Dependabot | `@sha256:be979e55...` | builds; same digest as cached tag | reproducible builds | Fixed (proposed) | needs digest PRs merged |
| DPA-SUPPLY-003 Python digest | not given | Confirmed | same | same | `@sha256:44cf1793...` | same | same | Fixed (proposed) | same |
| DPA-OBS-001 OCI labels | not given | Confirmed, low | no LABEL | title, description, source, revision, base | in Dockerfile | inspect | enables scoped cleanup and commit lookup | Fixed (proposed) | none |
| DPA-SEC-110 writable rootfs | not given | Confirmed | root could write code, packages, /etc | `read_only` + `/tmp` tmpfs | compose | Chromium, Wikipedia, pipeline, WAL, backup OK; root writes denied | no speed change | Fixed (proposed) | /tmp limited to 256 MB |
| DPA-PERF-102 CPU limit | not given | Confirmed, value from data | sweep: 2 CPU = unlimited; 1 CPU 1.5x slower | `cpus: 1.5` (VM has 2 vCPUs) | compose | sweep + benchmarks | API -1 %, one Chromium render ~+9 % vs 2 CPUs | Fixed (proposed) | VM checked 2026-12-01: 2 vCPUs |
| DPA-OBS-101 log growth | not given | Confirmed locally; VM daemon unknown | json-file, no daemon.json; docs: no rotation by default | `local` 10 MB x 5 | compose | inspect LogConfig | bounded at 5 files of 10 MB | Fixed (proposed) | none |
| DPA-OBS-102 service labels | not given | Mostly addressed | containers inherit image labels; Compose adds its own | none | (via OBS-001) | inspect | none | Already addressed | none |
| DPA-DEPLOY-102 container_name | not given | False positive here | single replica required; `--scale app=2` refused (exit 1) | keep | comment explains why | scale test | blocks unsafe scaling | False positive | none |
| DL3042 pip cache | lint | Not a real issue | Hadolint 2.12 and 2.15.1 honour `ENV PIP_NO_CACHE_DIR`; `pip cache dir`: disabled | none needed | flag added for clarity | hadolint, in-container | none | False positive | none |
| DL3008 apt pins | lint | Accepted | Debian drops old versions; Playwright adds 105 unpinned packages (105 to 210) | rely on base digest | `hadolint ignore` with reason | hadolint clean | none | Accepted risk | apt versions can change between builds |
| Extra: zombies | new | Confirmed | 2 per search | `init: true` | compose | 0 zombies | PID leak removed | Fixed (proposed) | none |
| Extra: deploy restarts when unchanged | new | Confirmed locally | new image ID each build makes Compose recreate | re-tag running image | deploy script | 0 failed probes | ~2 s outage avoided per no-change deploy | Fixed (proposed) | VM Compose version unverified |
| Extra: Docker Hub on every build | new | Confirmed during outage | `# syntax` lookup failed all builds | drop the line | Dockerfile | rebuilds incl. heredoc OK | builds no longer need the Hub frontend | Fixed (proposed) | offline base metadata lookup unverified |
| Extra: unused full Chrome | new | Confirmed | /proc shows headless shell only | `--only-shell` | Dockerfile | all checks | -630 MB disk, -197 MB compressed | Fixed (proposed) | none |
| Extra: stale proxy IP | new | Confirmed mechanism | subnets differ by creation order | pin subnet | compose | proxy-trust test, pinned network healthy | rate limits keep real IPs | Fixed (proposed) | must match VM subnet |
| Extra: pids limit | new | Confirmed | 3 browsers = 290 pids | 512 | compose | concurrency test | fork-bomb bound | Fixed (proposed) | none |
| Extra: Chromium sandbox | new | Blocked by host policy | 3 variants fail | none | none | sandbox tests | n/a | Accepted risk | renderer escape = container user |
| Extra: interrupted searches | new | Confirmed | 1 s grace: PENDING forever; 30 s: completes | `stop_grace_period: 30s` | compose | in-flight stop test | searches under 30 s finish | Partly fixed | longer searches; no PENDING clean-up in the app |
