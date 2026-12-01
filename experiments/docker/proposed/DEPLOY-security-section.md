<!-- Proposed new section for DEPLOY.md, to be added in the same commit as the
     proposed Dockerfile / docker-compose.yml / remote-deploy.sh. -->

## 7. Container security

**Who runs what**

| Step | User | Why |
|---|---|---|
| `npm ci`, `npm run build` | `node` (build stage) | runs third-party build tools; needs no privileges |
| `apt-get`, `playwright install --with-deps` | root | installs system libraries for Chromium |
| `pip install` | root, wheels only (`--only-binary=:all:`) | no package code runs during install |
| The app (uvicorn, Chromium) | uid 10001 | everything at runtime |

**Files.** Code, Python packages and the browser are owned by root and read-only for the app.
The container's root filesystem is read-only too, so not even root inside it can change them.
Writable: `/data` (database volume), `/backups` (host folder, owned by uid 10001), `/tmp`
(256 MB in memory: search scratch files, Chromium profile).

**Limits.** No Linux capabilities, `no-new-privileges`, 1.5 CPUs (of the VM's 2), 2 GB memory, 512 processes,
init process (reaps finished Chromium processes), logs rotated (5 x 10 MB), 30 s to finish a
running search on stop.

**Secrets** are files in `/etc/verifylens` (section 1). Compose mounts them as they are on the
host, so their owner and mode there are what count: `chown 10001`, `chmod 400`.

**Network.** The app only listens on `127.0.0.1:8000`. The Docker network's subnet is fixed in
`docker-compose.yml` so `FORWARDED_ALLOW_IPS` (its gateway, where Caddy's requests come from)
stays correct.

**Base images** are pinned by digest. Dependabot opens a PR when a new one is published; merging it
deploys the security update.

**Scans** (no installs needed):

```bash
docker run --rm -i hadolint/hadolint:v2.15.1 hadolint - < Dockerfile
docker save -o /tmp/vl.tar verifylens:latest
docker run --rm -v /tmp/vl.tar:/vl.tar:ro aquasec/trivy:0.76.2 image --input /vl.tar --severity HIGH,CRITICAL
```

**Known limits.** Chromium's own sandbox is off (Ubuntu blocks the user namespaces it needs); the
container is the isolation boundary. The image has Debian 12 packages with known, mostly unfixed
vulnerabilities; fixed ones arrive with base image updates. A search still running 30 s after a
deploy starts is stopped and stays "pending" in History.
