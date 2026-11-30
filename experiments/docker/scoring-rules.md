# Pre-registered evaluation rules

Written 2026-11-30, before any candidate was built or measured. Changes after results
exist must be listed at the bottom with a reason.

## Configurations compared

| ID | Image | Compose runtime config |
|---|---|---|
| B | production `Dockerfile`, unchanged | production `docker-compose.yml` semantics, unchanged |
| A | single-stage, built competently (not made worse on purpose) | hardened runtime config |
| C | hardened two-stage | hardened runtime config |
| D | hardened three-stage | hardened runtime config |
| E | frontend container + backend container | hardened runtime config on both |

"Hardened runtime config" is identical for A/C/D/E where the image allows it, so A vs C vs D vs E
measures the architecture and B vs the rest measures the hardening. If an image cannot run with a
control, that is recorded as a property of the image.

## Mandatory gates (fail = not selectable, no matter the score)

G1 required functional checks pass · G2 starts · G3 healthy · G4 non-root runtime ·
G5 no secrets in image (layer + history scan) · G6 DB + backup persist across replacement ·
G7 Playwright/Chromium works · G8 no unaccepted critical risk · G9 deploy/rollback compatible
(possibly with a documented script change).

## Criteria, weights, and metric -> criterion mapping

Each metric feeds exactly one criterion (no double counting). The audit's 7 dimensions map as:
Security + Supply chain -> Security; Reliability + Deployment readiness -> Reliability;
Maintainability + Observability -> Maintainability; Performance -> Runtime / Build / Image.

| Criterion | Weight | Points (sum 100) |
|---|---:|---|
| Security | 35 | S1 runtime user cannot modify code/deps/browsers (verified by write test) 15 · S2 read-only rootfs runs 10 · S3 all capabilities dropped 10 · S4 no-new-privileges 5 · S5 pids limit 5 · S6 third-party install code not run as root: npm 7.5, pip 7.5 · S7 base images digest-pinned 10 · S8 fixable CRITICAL/HIGH vulns: 20 minus 5 per fixable critical, minus 2 per fixable high, floor 0 · S9 only loopback/internal ports published 5 · S10 OS packages in runtime: 5 x min/this |
| Reliability | 25 | R1 functional checklist pass fraction x 60 · R2 time-to-healthy median: 15 x min/this · R3 graceful stop (exit handled, stop < grace, no zombies) 10 · R4 deploy + rollback script works: unchanged 15 / small change 10 / major change 0 |
| Maintainability + operations | 15 | M1 Dockerfile+compose instruction lines: 30 x min/this · M2 production containers: 1 -> 25, 2 -> 12 · M3 changes to deploy flow: none 20 / minor 10 / major 0 · M4 observability: OCI labels 5, bounded logs 5, health check 5 · M5 debuggability: one log stream + shell for exec 10 |
| Runtime performance | 10 | P1 mixed-API p95 latency 40 x min/this · P2 throughput 30 x this/max · P3 memory (idle + loaded peak, all containers summed) 30 x min/this |
| Build performance | 10 | B1 cold build median 40 x min/this · B2 frontend-only change 25 x min/this · B3 backend-only change 25 x min/this · B4 no-change rebuild 10 x min/this |
| Image / storage | 5 | I1 unique storage (all images, shared layers once) 70 x min/this · I2 layer count 30 x min/this |

## Tie rule

If two candidates differ by less than the measured run-to-run spread (max-min over repetitions)
or by less than 5 %, both get the better value. If final weighted totals differ by less than
3 points, prefer the simpler candidate (fewer stages, then fewer containers).

## Sensitivity weight sets (Sec / Rel / Maint / Runtime / Build / Image)

- Baseline: 35 / 25 / 15 / 10 / 10 / 5
- Security-focused: 50 / 25 / 10 / 5 / 5 / 5
- Performance-focused: 25 / 20 / 10 / 25 / 15 / 5
- Maintainability-focused: 25 / 25 / 35 / 5 / 5 / 5
- Resource-constrained VM: 25 / 20 / 15 / 20 / 5 / 15
- Equal: 16.67 each

## Changes after results

1. 2026-12-01, P3 memory: "memory" is measured as cgroup `anon` (process memory, not reclaimable),
   not `memory.current`. Reason: idle `memory.current` differed by 13-36 MB between B and C only in
   reclaimable file page cache (anon 80.8 MB in both, shmem 0), which depends on which files happened
   to be read. Effect: none for A-D (anon equal); E is slightly worse (nginx adds ~11 MB anon) where it
   would have been better on memory.current.
2. 2026-12-01, B4: "no change" uses reps 1-5; rep 6 re-exported the original image after the
   dependency-change builds (an export of different content, not a no-change build).
