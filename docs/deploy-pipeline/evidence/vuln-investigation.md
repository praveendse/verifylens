# Fixable HIGH and CRITICAL findings: investigation (2026-12-01)

Scanner: Trivy 0.76.2 (`aquasec/trivy@sha256:8f6bb947…`), image scanned as a
`docker save` tar. OS in image: Debian 12.15.

## Before: 6 fixable HIGH (image from `a7950b7`)

| CVE | Packages | Installed | Fixed in |
|---|---|---|---|
| CVE-2025-6020 | libpam-modules, libpam-modules-bin, libpam-runtime, libpam0g | 1.5.2-6+deb12u2 | 1.5.2-6+deb12u3 |
| CVE-2026-124851 | libzstd1 | 1.5.4+dfsg2-5 | 1.5.4+dfsg2-5+deb12u1 |
| CVE-2026-85091 | zlib1g | 1:1.2.13.dfsg-1 | 1:1.2.13.dfsg-1+deb12u1 |

## Cause
- `docker pull python:3.12-slim-bookworm` on 2026-12-01 returned the digest the
  Dockerfile already pins (`44cf1793…`, created 2026-11-24). A base update
  could not fix them.
- `apt list --upgradable` inside that base image (after `apt-get update`)
  listed exactly these 6 packages as upgradable from `oldstable-security`.
  The fixes exist in Debian, but the base image was built before they arrived.

## Fix (commit `4f8beff`, branch `harden/docker-container`)
`apt-get upgrade -y --no-install-recommends` before installing packages.

| | Before | After |
|---|---:|---:|
| Fixable CRITICAL | 0 | 0 |
| Fixable HIGH | 6 | **0** |
| CRITICAL (no fix) | 4 | 4 |
| Total findings | 621 | 616 |
| Functional checks | 31/31 | 31/31 |
| Zombies after search | 0 | 0 |

Installed after the fix (checked in the container): libpam0g 1.5.2-6+deb12u3,
libzstd1 1.5.4+dfsg2-5+deb12u1, zlib1g 1:1.2.13.dfsg-1+deb12u1.
Hadolint: unchanged (one info note, DL3066 on `USER node` in the build stage).

## Remaining fixable findings (not addressed, MEDIUM/LOW)
12 findings, all in `pip` 25.0.1 itself (two copies: base Python and the venv),
fixed in pip 25.3 to 26.2. pip is not used at runtime. Follow-up option:
remove pip from the venv after installing, or upgrade it in the build.

## The 4 CRITICAL without a Debian fix (exceptions until 2027-01-15)
| CVE | Package | Debian status | Checked exposure |
|---|---|---|---|
| CVE-2026-58016 | libglib2.0-0 | fix_deferred | chrome-headless-shell links libglib-2.0 |
| CVE-2025-7458 | libsqlite3-0 | affected | Python's `_sqlite3` links it: the app uses it |
| CVE-2026-6653 | libxml2 | fix_deferred | only libLLVM-15 links it; lxml not installed |
| CVE-2023-45853 | zlib1g | will_not_fix | `libz.so.1` does not contain the MiniZip function |

Owner of these exceptions: **not assigned yet** (placeholder in the file).

## Why weekly rebuilds matter now
With `apt-get upgrade`, a rebuild picks up new Debian fixes without a
Dockerfile change. The pipeline reuses an image only within the same ISO week
(DEP-04), so the first deploy each week rebuilds and rescans.
