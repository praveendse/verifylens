# Tasks: GHCR deploy pipeline

Spec: [docs/specs/deploy-pipeline.md](../specs/deploy-pipeline.md).
Branch: `ci/ghcr-pipeline`, stacked on `harden/docker-container` (separate PR).
Rule: nothing is pushed, merged or deployed, and Azure is not contacted, without
explicit approval.

| # | Task | Requirements | Output |
|---|---|---|---|
| T01 | Inspect repo, workflows, deploy script; verify GHCR facts in GitHub docs | all | spec "Verified facts" |
| T02 | Investigate the 6 fixable HIGH findings | DEP-07 | fixed on `harden/docker-container` (`apt-get upgrade`), evidence/vuln-investigation.md |
| T03 | Write spec, tasks, progress files | all | this folder |
| T04 | Registry client (OCI distribution API, Basic + Bearer auth): exists, resolve, labels, tag, list, delete | DEP-04, 14, 21 | `deploy/ci/registry.py` |
| T05 | Build IDs, tags, labels, inputs hash | DEP-02, 03, 04 | `deploy/ci/build.sh`, `deploy/ci/compose.build.yml` |
| T06 | Container test (hardened runtime, functional + in-container checks, replacement, stop) | DEP-05 | `deploy/ci/container-test.sh`, `deploy/tests/` |
| T07 | Scan + SBOM + vulnerability gate + exceptions file | DEP-06, 07, 08 | `deploy/ci/scan.sh`, `deploy/ci/vuln_gate.py`, `security/vulnerability-exceptions.toml` |
| T08 | Publish (push, digest from push, visibility check on GHCR) | DEP-09, 13 | `deploy/ci/publish.sh` |
| T09 | VM deploy script: pull by digest with temp credentials, label check, no-restart path, health wait, rollback, release log, VM retention | DEP-11, 12, 14 to 20, 22 to 24 | `deploy/remote-deploy.sh` |
| T10 | Retention policy (pure) + GHCR and local-registry adapters | DEP-21, 23 | `deploy/ci/retention.py` |
| T11 | Workflow: jobs, permissions, outputs, manual rollback input | DEP-01, 10, 11, 19 | `.github/workflows/deploy.yml` |
| T12 | Unit tests | DEP-02, 04, 07, 08, 21, 23 | `deploy/tests/test_*.py` |
| T13 | Local lifecycle test with a local registry (CI stage + simulated VM) | DEP-03 to 24 | `deploy/tests/lifecycle.sh`, evidence/ |
| T14 | DEPLOY.md: how it works, rollback, exceptions, first-run checklist | DEP-25 | DEPLOY.md |
| T15 | Final review: secrets in logs, permissions, hadolint/shellcheck, remaining risks | all | PROGRESS.md |
