# Progress: GHCR deploy pipeline

Tasks: [TASKS.md](TASKS.md). Spec: [deploy-pipeline.md](../specs/deploy-pipeline.md).
Evidence: [evidence/](evidence/). Branch `ci/ghcr-pipeline` (on top of `harden/docker-container`).
Nothing pushed, merged or deployed; Azure and GitHub not contacted (GitHub docs only read).

| Task | Status | Evidence / notes |
|---|---|---|
| T01 inspect, verify GHCR facts | done | spec "Verified facts" (docs read 2026-12-01) |
| T02 fixable HIGH | done | [vuln-investigation.md](evidence/vuln-investigation.md); fix is commit `4f8beff` on `harden/docker-container` |
| T03 spec, tasks, progress | done | |
| T04 registry client | done | `deploy/ci/registry.py`; tested against registry:2 (Basic auth). Bearer flow (GHCR) not exercised |
| T05 build ids, labels, inputs hash | done | lifecycle `build-v1`, `labels`, `inputs-tag`, `reuse` |
| T06 container test | done | lifecycle `container-test`: 31/31, 28/28 after replacement, zombies 0, exit 143 in 0.3 s |
| T07 scan + gate + exceptions | done | 15 unit tests; lifecycle `scan-gate`, `gate-blocks-without-exceptions` |
| T08 publish | done | lifecycle (digest from push == registry digest, inputs tag) |
| T09 VM deploy script | done | lifecycle deploy/rollback/retention checks; ShellCheck clean |
| T10 retention | done | 14 unit tests; lifecycle `registry-*` against registry:2 |
| T11 workflow | done | actionlint 1.7.12 clean. **Not run on GitHub** |
| T12 unit tests | done | `python -m pytest deploy/tests -q`: 29 passed |
| T13 local lifecycle | done | **32/32 passed**, [summary.json](evidence/lifecycle-2026-12-01/summary.json) |
| T14 DEPLOY.md | done | section 6 rewritten: flow, versions and rollback, gate, first-run checklist |
| T15 final review | done | below |

## Lifecycle run (2026-12-01, local registry:2 standing in for GHCR)

| Scenario | Checks | Result |
|---|---|---|
| V1 build, container test, scan, gate negative test, publish, labels, first deploy, seed data, no build on VM | 9 | pass |
| V2 replace v1, data kept, manual `docker compose up -d` does not restart | 3 | pass |
| S3 docs-only commit: image reused, no restart | 2 | pass |
| S4 image never healthy: automatic rollback, healthy, git reset, data kept | 3 | pass |
| S5/S6 bad digest, wrong labels: container untouched | 2 | pass |
| S7 four more versions: VM keeps exactly the last 3; unrelated images untouched | 3 | pass |
| S8 rollback by digest (local image; removed image pulled again with the token); data kept | 3 | pass |
| S9 registry: protect honoured, keep 5 successful, never-deployed kept 3 days then deleted | 4 | pass |
| S10 password in no log, temporary Docker config removed, ~/.docker untouched | 3 | pass |

Test-harness bugs found and fixed during the runs (not pipeline bugs): the leftover-login
check failed under `pipefail` twice (`grep` with no match, then `find` on unreadable
directories). The check was verified both ways (0 normally, 1 with a planted file).

## Must be verified on GitHub Actions (cannot be tested locally)

| # | What | Requirement | How to check on the first run | Result (run 46576295742, 2026-12-01) |
|---|---|---|---|---|
| G1 | `GITHUB_TOKEN` can push to and read from GHCR (Bearer token flow) | DEP-09, 14 | image job "Publish" and "Result" steps succeed | verified: pushed, tagged, labels read |
| G2 | Package is created private and linked to the repo | DEP-13 | "Package must be private" step; package page | verified the check: package was created **public**; run stopped before deploy; set to private by hand; anonymous pull now 401 |
| G3 | Deploy job token (`packages: read`) can pull the private image on the VM | DEP-11 | deploy log "Image ... revision ..." line | verified: VM pulled the private image by digest |
| G4 | Token-based version delete works (GitHub public preview; REST page says classic PAT) | DEP-21 | record job retention step (continue-on-error) | **not yet exercised** (only 1 version exists) |
| G5 | `/users/{owner}/packages/...` lists a private user-owned package with `GITHUB_TOKEN` | DEP-21 | record job retention output | verified: listed 1 version with its tags |
| G6 | GitHub runner pushes a single-platform manifest (or index) and `registry.py labels` reads it | DEP-03 | image job "Result" step | verified: revision and build-id labels read |
| G7 | Compose v5.8.0 on the VM accepts `up -d --no-build` with these files | DEP-15 | deploy log; `docker compose config -q` on the VM beforehand | verified: deploy succeeded with Compose v5.8.0 |
| G8 | `flock` and `tac` exist on the VM (Ubuntu 24.04 coreutils/util-linux: expected) | DEP-22 | deploy log | verified: deploy ran (lock, release log) |
| G9 | Container test on the runner: Chromium, Wikipedia reachable | DEP-05 | image job "Container test" | verified: container test passed on the runner |
| G10 | Manual rollback via **Run workflow** with `image_digest` | DEP-19 | run once after the first deploy | **not yet exercised** (needs a second version) |

## Risks and assumptions

| Risk / assumption | Impact | Mitigation |
|---|---|---|
| GHCR "currently free" may change (1 month notice promised) | cost | keep-5 retention; ~400 MB per version compressed, shared layers |
| Docs conflict on default visibility | private image could become public | DEP-13 check fails the run if not private |
| Token delete is a preview feature | old versions pile up | step is continue-on-error with a visible error; manual delete or fine-grained PAT (open question 2) |
| Exceptions expire 2027-01-15 (owner: praveendse) | deploys stop on expiry until reviewed | reminder ~2027-01-08; expiry blocks deploys, so it cannot be forgotten silently |
| New unfixed CRITICAL published for a Debian package | deploys blocked until an exception is added | intended (user requirement); documented in DEPLOY.md |
| Container test needs live Wikipedia (and makes one failing Gemini call with a dummy key) | Wikipedia outage blocks deploys | re-run; rollback path needs no test of a new image |
| Inputs hash uses git trees, not the build context after `.dockerignore` | test-only backend changes also rebuild | conservative (extra rebuild, never a stale image) |
| Weekly rebuild only happens when something is pushed | Debian fixes wait for the next push | weekly `security.yml` scan reports new findings |
| `docker login` writes the token to a temp file (Docker's warning) | file readable by the deploy user during the pull | dir mode 700, deleted on every exit path (tested); token expires with the job |
| Old VM-built images not cleaned automatically | disk | one-time manual step in DEPLOY.md checklist |
| 12 fixable MEDIUM/LOW in `pip` | low | follow-up: remove pip from the runtime venv |
| Debian 12 is `oldstable` | fewer fixes over time | open question 3 |
| The workflow and both PRs are unreviewed | | review before merge; merge hardening PR first |

## First run on GitHub (2026-12-01)
Run [46576295742](https://github.com/praveendse/verifylens/actions/runs/46576295742):
- Attempt 1: tests, build, container test, scan and publish passed; "Package must be private"
  failed (`package visibility: public`), deploy skipped, site untouched. Package set to private
  on GitHub; anonymous token request refused and manifest read returned HTTP 401.
- Attempt 2 (re-run failed jobs): image reused (no rebuild), deployed
  `ghcr.io/praveendse/verifylens@sha256:f9cebb4f…` (revision `f75bb5a`, build
  `f75bb5a-run-46576295742-1`), container healthy, marker `deployed-run-46576295742-2`,
  retention: 1 version, nothing deleted. Public health check 200. No token in the logs.

## Log
- 2026-12-01: branch `ci/ghcr-pipeline` created from `harden/docker-container`.
- 2026-12-01: fixable HIGH fixed on the hardening branch (`4f8beff`), pipeline branch rebased.
- 2026-12-01: implementation, unit tests (29), lifecycle 32/32.
- 2026-12-01: merged (#17); first GitHub run verified G1-G3, G5-G9. G4 and G10 pending.
