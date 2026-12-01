#!/usr/bin/env python3
"""Vulnerability gate for the image scan. Spec: DEP-06, DEP-07, DEP-08.

    vuln_gate.py <trivy-image.json> <exceptions.toml> [--today YYYY-MM-DD] [--summary out.md]

Reads a Trivy JSON report (vulnerability + secret scanners) and the exceptions
file. Prints a report of every finding by severity, then:

  FAIL  fixable CRITICAL without a valid exception
  FAIL  unfixed CRITICAL without a valid exception
  FAIL  any secret found in the image
  FAIL  exceptions file invalid (missing field, lifetime > 90 days, expired and still needed)
  WARN  fixable HIGH (listed with the fixed version)
  WARN  stale exception (matches nothing any more: remove it)

Exit 0 = pass, 1 = gate failed, 2 = bad input. Standard library only.
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import sys
import tomllib

MAX_DAYS = 90
REQUIRED = ("id", "package", "reason", "owner", "created", "expires")
SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN")


def load_findings(report: dict) -> tuple[list[dict], list[dict]]:
    vulns, secrets = [], []
    for result in report.get("Results") or []:
        for v in result.get("Vulnerabilities") or []:
            vulns.append({
                "id": v["VulnerabilityID"], "package": v["PkgName"], "severity": v.get("Severity", "UNKNOWN"),
                "installed": v.get("InstalledVersion", ""), "fixed": v.get("FixedVersion", ""),
                "status": v.get("Status", ""), "title": (v.get("Title") or "")[:100], "target": result.get("Target", ""),
            })
        for s in result.get("Secrets") or []:
            secrets.append({"rule": s.get("RuleID", ""), "target": result.get("Target", ""), "line": s.get("StartLine")})
    return vulns, secrets


def check_exceptions(entries: list[dict], today: dt.date) -> tuple[dict, list[str]]:
    """-> ({(id, package): entry} for usable entries, [errors about the file itself])."""
    valid, errors = {}, []
    for i, e in enumerate(entries, 1):
        where = f"exception #{i} ({e.get('id', '?')}/{e.get('package', '?')})"
        missing = [f for f in REQUIRED if not str(e.get(f, "")).strip()]
        if missing:
            errors.append(f"{where}: missing {', '.join(missing)}")
            continue
        created, expires = e["created"], e["expires"]
        if not isinstance(created, dt.date) or not isinstance(expires, dt.date):
            errors.append(f"{where}: created/expires must be TOML dates (YYYY-MM-DD)")
            continue
        if (expires - created).days > MAX_DAYS:
            errors.append(f"{where}: lifetime {(expires - created).days} days > {MAX_DAYS}")
            continue
        e = dict(e, expired=expires < today)
        valid[(e["id"], e["package"])] = e
    return valid, errors


def evaluate(report: dict, exceptions: list[dict], today: dt.date) -> dict:
    vulns, secrets = load_findings(report)
    usable, file_errors = check_exceptions(exceptions, today)
    failures, warnings = list(file_errors), []
    used = set()

    for v in vulns:
        if v["severity"] != "CRITICAL":
            continue
        key = (v["id"], v["package"])
        exc = usable.get(key)
        kind = "fixable" if v["fixed"] else f"unfixed ({v['status'] or 'no fix'})"
        if exc and not exc["expired"]:
            used.add(key)
            continue
        if exc and exc["expired"]:
            used.add(key)
            failures.append(f"CRITICAL {v['id']} in {v['package']}: exception expired {exc['expires']} (owner {exc['owner']})")
        else:
            fix = f", fixed in {v['fixed']}" if v["fixed"] else ""
            failures.append(f"CRITICAL {kind} {v['id']} in {v['package']} {v['installed']}{fix}: no exception")

    for v in vulns:
        if v["severity"] == "HIGH" and v["fixed"]:
            warnings.append(f"HIGH fixable {v['id']} in {v['package']} {v['installed']} -> {v['fixed']}")
    for key, e in usable.items():
        if key not in used:
            warnings.append(f"stale exception {key[0]}/{key[1]}: no longer found, remove it")
    for s in secrets:
        failures.append(f"secret in image: rule {s['rule']} in {s['target']} line {s['line']}")

    counts = collections.Counter(v["severity"] for v in vulns)
    fixable = collections.Counter(v["severity"] for v in vulns if v["fixed"])
    return {
        "total": len(vulns),
        "by_severity": {s: counts.get(s, 0) for s in SEVERITIES},
        "fixable_by_severity": {s: fixable.get(s, 0) for s in SEVERITIES},
        "secrets": len(secrets),
        "exceptions_used": sorted(f"{k[0]}/{k[1]}" for k in used),
        "failures": failures,
        "warnings": sorted(set(warnings)),
        "critical_high": [v for v in vulns if v["severity"] in ("CRITICAL", "HIGH")],
        "passed": not failures,
    }


def markdown(result: dict) -> str:
    lines = ["## Image vulnerability gate: " + ("PASSED" if result["passed"] else "FAILED"), "",
             "| Severity | Total | Fixable |", "|---|---:|---:|"]
    for s in SEVERITIES:
        lines.append(f"| {s} | {result['by_severity'][s]} | {result['fixable_by_severity'][s]} |")
    lines += ["", f"Secrets found: {result['secrets']}. Exceptions used: {', '.join(result['exceptions_used']) or 'none'}.", ""]
    if result["failures"]:
        lines += ["**Blocking:**", ""] + [f"- {f}" for f in result["failures"]] + [""]
    if result["warnings"]:
        lines += ["**Warnings:**", ""] + [f"- {w}" for w in result["warnings"]] + [""]
    crit = [v for v in result["critical_high"] if v["severity"] == "CRITICAL"]
    if crit:
        lines += ["| CRITICAL | Package | Installed | Fixed | Status |", "|---|---|---|---|---|"]
        lines += [f"| {v['id']} | {v['package']} | {v['installed']} | {v['fixed'] or '-'} | {v['status']} |" for v in crit]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    today = dt.date.today()
    if "--today" in argv:
        today = dt.date.fromisoformat(argv[argv.index("--today") + 1])
    try:
        with open(argv[0]) as f:
            report = json.load(f)
        with open(argv[1], "rb") as f:
            exceptions = tomllib.load(f).get("exception", [])
    except (OSError, ValueError) as e:
        print(f"vuln_gate: cannot read input: {e}", file=sys.stderr)
        return 2
    result = evaluate(report, exceptions, today)
    md = markdown(result)
    print(md)
    if "--summary" in argv:
        with open(argv[argv.index("--summary") + 1], "a") as f:
            f.write(md)
    if "--json" in argv:
        with open(argv[argv.index("--json") + 1], "w") as f:
            json.dump(result, f, indent=1, default=str)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
