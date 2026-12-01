# Deploying VerifyLens (internal server)

One Docker container serves the website and the API. The database lives in a
Docker volume. Secrets are files on the server, never in the image.

## 1. One-time server setup

Needs Docker Engine + the Compose plugin (Ubuntu: `sudo apt install docker.io docker-compose-v2`).

```bash
# Secrets: one file each, readable only by the container user (uid 10001)
sudo mkdir -p /etc/verifylens
python3 -c "import secrets; print(secrets.token_urlsafe(48))" | sudo tee /etc/verifylens/jwt_secret_key >/dev/null
sudo sh -c 'printf "%s" "PASTE-GEMINI-KEY-HERE" > /etc/verifylens/gemini_api_key'
sudo chown 10001 /etc/verifylens/* && sudo chmod 400 /etc/verifylens/*

# Backup folder
sudo mkdir -p /srv/verifylens-backups && sudo chown 10001 /srv/verifylens-backups
```

## 2. Start

```bash
cd task03
BACKUP_DIR=/srv/verifylens-backups docker compose up -d --build
docker compose ps           # STATUS should become "healthy"
docker compose logs -f app  # Ctrl+C to stop following
```

The app listens on `127.0.0.1:8000` only. Put your internal reverse proxy
(nginx/Caddy with HTTPS) or VPN in front of it, and set
`FORWARDED_ALLOW_IPS=<proxy IP>` so rate limits see real user IPs.

## 3. First admin (new database only)

```bash
docker compose exec app python -m scripts.bootstrap_admin --username admin
```

### Moving the existing database instead

```bash
cd backend && python -m scripts.backup_db --dest ../migrate   # on the old machine
docker compose cp ./migrate/search_history-*.db app:/data/search_history.db
docker compose restart app
```

## 4. Daily backups (host crontab)

```cron
0 2 * * * cd /path/to/task03 && docker compose exec -T app python -m scripts.backup_db --keep 14
```

Copy `/srv/verifylens-backups` to another machine too.
**Restore:** `docker compose stop app`, copy a backup to `/data/search_history.db`
(as above), delete any `-wal`/`-shm` files next to it, `docker compose start app`.

## 5. Everyday tasks

| Task | Command |
|---|---|
| Update to new code | Automatic on every push to `main` (section 6). By hand: `git pull && docker compose up -d --build` |
| User forgot password | Admin: **User management → Edit existing account → Reset password** |
| Only admin forgot password | `docker compose exec app python -m scripts.reset_password --username admin` |
| Rotate login secret | Replace `/etc/verifylens/jwt_secret_key`, `docker compose restart app` (everyone is logged out) |

## 6. Automatic deploys (GitHub Actions)

Every push to `main` runs the frontend and backend checks, then
[.github/workflows/deploy.yml](.github/workflows/deploy.yml) SSHes into the VM
and runs [deploy/remote-deploy.sh](deploy/remote-deploy.sh): fast-forward to
that commit, rebuild, restart, wait for "healthy". A failed build leaves the
old container running. A container that never turns healthy is rolled back to
the previous code and image. Redeploy by hand: **Actions → Deploy → Run workflow**.

### One-time setup

**On your own machine**, make a key used only for deploys (no passphrase):

```bash
ssh-keygen -t ed25519 -N "" -C github-deploy -f verifylens-deploy
```

**On the VM**, as the user that will deploy:

```bash
# 1. Allow the key
cat verifylens-deploy.pub >> ~/.ssh/authorized_keys

# 2. This user must run docker without sudo
sudo usermod -aG docker "$USER"     # log out and back in afterwards

# 3. The checkout must be on main, cloned over https, with no local commits
cd /path/to/task03 && git status && git remote -v

# 4. If you started it with variables (BACKUP_DIR, FORWARDED_ALLOW_IPS...),
#    keep them in a .env file next to docker-compose.yml (Compose reads it
#    automatically) or in /etc/verifylens/deploy.env, so automatic deploys
#    use the same ones:
printf 'BACKUP_DIR=/srv/verifylens-backups\n' >> .env
```

**Host key** (pins the VM's identity so the deploy can't be redirected):

```bash
ssh-keyscan -t ed25519 verifylens.koreacentral.cloudapp.azure.com
# compare its fingerprint with, on the VM:
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

**GitHub → repo Settings → Secrets and variables → Actions → New repository secret:**

| Secret | Value |
|---|---|
| `VM_HOST` | `verifylens.koreacentral.cloudapp.azure.com` |
| `VM_USER` | the VM user from above |
| `VM_APP_DIR` | absolute path of the checkout, e.g. `/home/azureuser/task03` |
| `VM_SSH_KEY` | full contents of `verifylens-deploy` (the private key) |
| `VM_SSH_KNOWN_HOSTS` | the full line printed by `ssh-keyscan` |

Then delete the private key file from your machine.

**Azure:** the VM's network security group must allow inbound port 22 from
GitHub Actions. Keep SSH password login disabled (key only).

Broken code that reaches `main` is never deployed (the checks run again first),
but it does block deploys until fixed. Don't mark the PR checks as "required"
in branch protection: they only run when their folder changes, so other PRs
would wait forever.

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

## Rules

- **Run one container only.** SQLite and the rate limits don't support several copies.
- The database must be on a local disk (Docker volume), not a network share.
- The schema upgrades itself at startup (it only adds columns); take a backup before updating anyway.
