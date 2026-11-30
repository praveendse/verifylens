"""Trivy image JSON -> counts by severity, fixable vs not, by package type; secrets."""
import collections
import json
import sys

d = json.load(open(sys.argv[1]))
sev = collections.Counter()
fix = collections.Counter()
by_class = collections.defaultdict(collections.Counter)
seen = set()
secrets = []
for r in d.get("Results", []):
    for v in r.get("Vulnerabilities") or []:
        key = (v["VulnerabilityID"], v["PkgName"], v.get("InstalledVersion"))
        if key in seen:
            continue
        seen.add(key)
        s = v.get("Severity", "UNKNOWN")
        sev[s] += 1
        if v.get("FixedVersion"):
            fix[s] += 1
        by_class[r.get("Type", r.get("Class"))][s] += 1
    for s in r.get("Secrets") or []:
        secrets.append({"target": r.get("Target"), "rule": s.get("RuleID"), "severity": s.get("Severity")})
fixable_hc = [
    {"id": v["VulnerabilityID"], "pkg": v["PkgName"], "installed": v.get("InstalledVersion"), "fixed": v.get("FixedVersion"), "sev": v["Severity"]}
    for r in d.get("Results", []) for v in (r.get("Vulnerabilities") or [])
    if v.get("FixedVersion") and v.get("Severity") in ("CRITICAL", "HIGH")
]
os_info = d.get("Metadata", {}).get("OS", {})
print(json.dumps({"image": d.get("ArtifactName"), "os": os_info, "total": sum(sev.values()), "severity": dict(sev),
                  "fixable": dict(fix), "by_type": {k: dict(v) for k, v in by_class.items()},
                  "fixable_critical_high": fixable_hc, "secrets": secrets}, indent=1))
