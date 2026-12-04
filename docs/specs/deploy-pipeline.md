# Deploy pipeline: build once in CI, deploy the same image by digest
Status: Draft (2026-12-01; not yet reviewed). Implementation tracked in
[docs/deploy-pipeline/](../deploy-pipeline/).

## Goal
The image that passed the tests and the security gate is the image that runs on
the VM: built once by GitHub Actions, published to GHCR, pulled by digest. A
failed deploy restores the last good version. Old versions are cleaned up
without ever removing the running or rollback version.

## Today (before this change)
`deploy.yml` runs the frontend and backend checks, then `remote-deploy.sh`
rebuilds the image **on the VM** (2 vCPUs, 3.8 GB, no swap) while the site runs.
The built image is never tested as a container in CI and is never scanned
before it serves traffic. Rollback goes one version back (`verifylens:previous`).

## Must not change
App behaviour, the hardened two-stage `Dockerfile`, the hardened
`docker-compose.yml` settings (read-only root filesystem, `cap_drop: ALL`,
`no-new-privileges`, `init`, limits, log rotation, pinned subnet), the
`verifylens-data` volume, the backups folder, the secret files in
`/etc/verifylens`, Caddy and its configuration, the single-container design.
A manual `docker compose up -d --build` on the VM keeps working.

## Definitions
- **Build ID**: `<sha7>-run-<run_id>-<run_attempt>`, e.g. `4f8beff-run-12345678901-1`.
- **Image tag**: `sha-<build ID>`, unique per build. Never moved, never reused.
- **Digest**: the registry's content address of the image (`sha256:…`).
  The VM deploys `ghcr.io/<owner>/verifylens@<digest>`, never a tag.
- **Inputs hash**: hash of everything that goes into the image
  (`Dockerfile`, `.dockerignore`, `backend/`, `frontend/` git trees) plus the
  ISO week. Same inputs in the same week reuse the already-verified image.
- **Successful version**: an image that became healthy on the VM. Marked in
  GHCR with a `deployed-run-<run_id>-<attempt>` tag and on the VM in the
  release log.

## Requirements

| ID | Requirement | Status / tests |
|---|---|---|
| **Build and identity** | | |
| DEP-01 | The image is built only in GitHub Actions, after the frontend and backend checks pass. The VM never builds during an automatic deploy. | Verified on GitHub (run 46576295742). Local: `lifecycle.sh` |
| DEP-02 | Every build gets a unique tag `sha-<sha7>-run-<run_id>-<run_attempt>`. A re-run of the same workflow gets a new tag. | Tested (local): `lifecycle.sh` check `build-v1` |
| DEP-03 | OCI labels hold the full commit SHA (`revision`), build time (`created`), the tag (`version`), source, title, plus `io.verifylens.ci.run-id`, `run-attempt`, `ref` and `inputs`. | Tested (local): `lifecycle.sh` label check |
| DEP-04 | If an image with the same inputs hash already exists in the registry, it is reused (no build, no restart). `force_rebuild` on a manual run skips reuse and the layer cache (DEP-26). The ISO week in the hash forces at least one rebuild a week, so Debian security updates (`apt-get upgrade`) arrive. | Tested (local): `lifecycle.sh` checks `inputs-tag`, `reuse`. Weekly rebuild: by construction (ISO week in the hash), not tested |
| DEP-26 | A build reuses unchanged layers from the GitHub Actions cache (BuildKit `type=gha`, scope `verifylens-image`, `mode=max`), so a code change rebuilds, pushes and pulls only the changed layers. Only the image job on `main` reads and writes it; the runtime token goes to the Build step only. The Debian update step takes the ISO week as a build argument (`SECURITY_REFRESH`), so it re-runs at least weekly even when cached. A cache miss or cache service error means a full build, never a failed deploy (`ignore-error=true`). | Tested (local, `type=local` cache): same-week code change reuses the dependency layers, a new week re-runs the Debian step only, `force_rebuild` re-runs everything and still writes the cache, real `build.sh` build keeps all DEP-03 labels. GitHub (run 47275348987, fresh runners, `type=gha`): after a frontend change the `npm ci` and Debian steps came from the cache and the reused layers kept their digests; build 117 s with an empty cache (includes writing it), 40 s warm. Publish and VM pull savings: not yet measured on `main` |
| **Verify before publishing** | | |
| DEP-05 | Before it is pushed, the built image runs as a container with the production hardening and must pass: health check, functional checks, in-container checks (non-root, read-only, zero zombies, backup), data kept across a container replacement, clean stop. | Tested (local): `lifecycle.sh` check `container-test` (runs `deploy/ci/container-test.sh`) |
| DEP-06 | Trivy scans the image (vulnerabilities, secrets) and produces a CycloneDX SBOM. All findings are reported (job summary + artifact). | Tested (local): `lifecycle.sh` check `scan-gate` (runs `deploy/ci/scan.sh`) |
| DEP-07 | The gate fails on: a fixable CRITICAL without a valid exception; an unfixed CRITICAL without a valid exception; any secret found in the image; an invalid or expired exception that is still needed. Fixable HIGH findings are reported as warnings with their fix version. | Tested: `test_vuln_gate.py` |
| DEP-08 | Exceptions live in `security/vulnerability-exceptions.toml`. Each needs: CVE id, package, reason, owner, created and expires dates. Maximum lifetime 90 days. Exceptions that no longer match anything are reported as stale. | Tested: `test_vuln_gate.py` |
| DEP-09 | The pushed image is the tested image: it is pushed after the checks from the same local image, and the digest comes from the push. Nothing is rebuilt after the checks. | Tested (local): `lifecycle.sh` (labels and digest checked on the "VM") |
| **Credentials** | | |
| DEP-10 | Only the publishing and cleanup jobs get `packages: write`. The deploy job gets `packages: read`. Every other job has `contents: read` only. | Review (`deploy.yml`); runs on GitHub with these permissions (run 46576295742) |
| DEP-11 | The deploy job passes its short-lived `GITHUB_TOKEN` to the VM over the SSH session's stdin, never as a command argument or environment variable of `ssh`. The VM logs in with `--password-stdin` into a temporary `DOCKER_CONFIG` directory (mode 700) that is deleted on every exit path. | Tested (local): `lifecycle.sh` (token absent from logs, temp config removed) |
| DEP-12 | No step prints the token. `set -x` is never used in scripts that hold it. | Tested (local): log grep in `lifecycle.sh` |
| DEP-13 | The GHCR package is private. The workflow checks the package visibility after publishing and fails if it is public. | Verified on GitHub: caught the public package on the first run (run 46576295742) |
| **Deploy** | | |
| DEP-14 | The VM pulls `ghcr.io/<owner>/verifylens@<digest>`, then checks that the pulled image carries the expected `revision` and build ID labels before using it. A mismatch or failed pull stops the deploy before the running container is touched. | Tested (local): `lifecycle.sh` bad-digest and wrong-label cases |
| DEP-15 | The pulled image is tagged `verifylens:latest` locally, so `docker-compose.yml` and manual commands (`docker compose up -d`, `restart`) keep working unchanged. | Tested (local) |
| DEP-16 | If the target digest is already running, the container is not restarted (compose changes are still applied). | Tested (local): `lifecycle.sh` same-digest case |
| DEP-17 | After `up`, the deploy waits for Docker's health check (180 s) and checks that the container runs the target image. | Tested (local) |
| **Rollback** | | |
| DEP-18 | If the new container does not become healthy, the script restores the image that was running before, waits until it is healthy again, and exits non-zero. Git is reset to the previous commit. | Tested (local): `lifecycle.sh` broken-image case |
| DEP-19 | A manual run (`workflow_dispatch`) with `image_digest` redeploys any retained version without building. | Tested (local): `lifecycle.sh` rollback-by-digest case; not yet run on GitHub |
| DEP-20 | Data in `verifylens-data` and `/backups` survives every deploy and rollback. | Tested (local): record count checked after each step |
| **Retention** | | |
| DEP-21 | GHCR keeps the 5 most recent successful versions. Versions that never deployed successfully are deleted after 3 days. | Tested: `test_retention.py`; GHCR listing verified, deletion not yet exercised |
| DEP-22 | The VM keeps the images of the last 3 successful deploys and deletes older pulled images. | Tested (local): `lifecycle.sh` retention case |
| DEP-23 | Never deleted, on either side: the image of the running container, the rollback image, the newest successful version. Cleanup refuses to run if its plan would leave no successful version. | Tested: `test_retention.py`, `lifecycle.sh` |
| DEP-24 | VM cleanup only removes images pulled from the configured registry repository (`ghcr.io/<owner>/verifylens`). It never runs `docker system prune`, `image prune` or `builder prune`. | Tested (local) |
| **Operations** | | |
| DEP-25 | DEPLOY.md explains: how a deploy works, manual rollback, the exception file, what to check after the first run. | Review |

## Acceptance criteria
- **DEP-01/09/14** Given a push to main, when the workflow succeeds, then the
  container on the VM runs an image whose digest equals the digest the
  publishing job printed, and whose `revision` label equals the pushed commit.
- **DEP-07** Given an image with a fixable CRITICAL not in the exceptions file,
  when the gate runs, then the job fails and nothing is pushed.
- **DEP-08** Given an exception whose `expires` date has passed, when the
  matching CVE is still present, then the gate fails and names the exception.
- **DEP-11** Given any deploy, when it finishes (success, failure or rollback),
  then the temporary Docker config directory no longer exists and the token
  appears in no log.
- **DEP-16** Given a docs-only commit in the same week, when it deploys, then the
  container's `StartedAt` does not change.
- **DEP-18** Given an image whose health check fails, when it is deployed, then
  the previous image is running and healthy again and the job fails.
- **DEP-21/22/23** Given 7 successful deploys, then GHCR holds the latest 5, the
  VM holds the latest 3, and the running and rollback images are among them.

## Errors and edge cases
| Case | Behaviour |
|---|---|
| GHCR unreachable during deploy | Pull fails, running site untouched, job fails |
| Token expired (job > 6 h on GitHub-hosted runners) | Same as above |
| Deploy job re-run (`run_attempt` 2) | Same digest as attempt 1 is deployed (image job output reused); if the image job re-runs it builds a new tag |
| Concurrent pushes | `concurrency: deploy-production` serialises them (unchanged) |
| Actions cache empty, evicted (10 GB per repository, least recently used first) or unreachable | Full build as before; slower, not a failure (DEP-26) |
| Rollback image missing on VM | Rollback cannot run; the job fails loudly (site may be down). Mitigated by DEP-23 |
| VM has old locally built images (before this change) | Not removed automatically (DEP-24); one-time manual cleanup in DEPLOY.md |
| New unfixed CRITICAL published for a Debian package | Gate fails until an exception is added or the base image is updated (by design, DEP-07) |

## Out of scope
Multi-architecture images, image signing (cosign) and provenance verification
on the VM, a staging environment, blue-green deploys, moving off Debian 12.

## Verified facts (GitHub docs, read 2026-12-01)
- "Container image storage and bandwidth for the Container registry is currently
  free." GitHub will give "at least one month in advance" notice of a change.
  The page does not say "private" explicitly in that sentence.
- Visibility: the docs disagree. "When you first publish a package, the default
  visibility is private" vs "The package inherits the visibility … of the
  repository where the workflow is run". Hence DEP-13 checks it.
- A package published from a workflow with `GITHUB_TOKEN` is linked to the
  repository, and workflows in that repository get access automatically.
- Deleting versions with `GITHUB_TOKEN` needs `admin` on the package (granted
  by default to the publishing repository) and is "currently in public preview
  and subject to change". The REST page also says a classic PAT is required.
- `GITHUB_TOKEN` "expires when the job finishes"; at most 6 hours on
  GitHub-hosted runners.

## Open questions
1. ~~Owner for the 4 CRITICAL exceptions~~ Resolved 2026-12-01: praveendse.
2. If GHCR rejects deletion with `GITHUB_TOKEN`, use a fine-grained PAT stored
   as a secret, or keep cleanup manual?
3. Debian 12 is now `oldstable`. When to move the base to Debian 13?
