"""Unit tests for deploy/ci/vuln_gate.py. Spec: DEP-06, DEP-07, DEP-08.

Run: python -m pytest deploy/tests -q
"""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
import vuln_gate  # noqa: E402

TODAY = dt.date(2026, 12, 1)


def report(*vulns, secrets=()):
    return {"Results": [{"Target": "img (debian 12)", "Vulnerabilities": [
        {"VulnerabilityID": i, "PkgName": p, "Severity": s, "InstalledVersion": "1", "FixedVersion": f, "Status": st}
        for i, p, s, f, st in vulns], "Secrets": list(secrets)}]}


def exc(id_="CVE-1", pkg="libx", created=dt.date(2026, 12, 1), expires=dt.date(2027, 1, 15), **kw):
    e = {"id": id_, "package": pkg, "reason": "r", "owner": "o", "created": created, "expires": expires}
    e.update(kw)
    return e


def test_clean_image_passes():
    """DEP-07: no CRITICAL, no secrets -> pass."""
    r = vuln_gate.evaluate(report(("CVE-9", "liby", "HIGH", "", "affected")), [], TODAY)
    assert r["passed"] and r["by_severity"]["HIGH"] == 1


def test_fixable_critical_without_exception_blocks():
    """DEP-07: a newly introduced fixable CRITICAL blocks."""
    r = vuln_gate.evaluate(report(("CVE-1", "libx", "CRITICAL", "2.0", "fixed")), [], TODAY)
    assert not r["passed"] and "fixable" in r["failures"][0]


def test_unfixed_critical_without_exception_blocks():
    """DEP-07: unresolved CRITICALs need a documented exception."""
    r = vuln_gate.evaluate(report(("CVE-1", "libx", "CRITICAL", "", "fix_deferred")), [], TODAY)
    assert not r["passed"] and "unfixed" in r["failures"][0]


def test_valid_exception_allows_critical():
    """DEP-08."""
    r = vuln_gate.evaluate(report(("CVE-1", "libx", "CRITICAL", "", "affected")), [exc()], TODAY)
    assert r["passed"] and r["exceptions_used"] == ["CVE-1/libx"]


def test_exception_is_per_package():
    """DEP-08: an exception for one package does not cover the same CVE elsewhere."""
    r = vuln_gate.evaluate(report(("CVE-1", "liby", "CRITICAL", "", "affected")), [exc()], TODAY)
    assert not r["passed"]


def test_expired_exception_blocks():
    """DEP-08: time-limited: after expiry the finding blocks again."""
    r = vuln_gate.evaluate(report(("CVE-1", "libx", "CRITICAL", "", "affected")),
                           [exc(created=dt.date(2026, 10, 1), expires=dt.date(2026, 11, 30))], TODAY)
    assert not r["passed"] and "expired" in r["failures"][0]


def test_expires_today_is_still_valid():
    r = vuln_gate.evaluate(report(("CVE-1", "libx", "CRITICAL", "", "affected")),
                           [exc(created=dt.date(2026, 11, 1), expires=TODAY)], TODAY)
    assert r["passed"]


def test_lifetime_over_90_days_is_rejected():
    """DEP-08: max 90 days."""
    r = vuln_gate.evaluate(report(), [exc(created=dt.date(2026, 12, 1), expires=dt.date(2027, 3, 2))], TODAY)
    assert not r["passed"] and "lifetime" in r["failures"][0]


def test_missing_field_is_rejected():
    r = vuln_gate.evaluate(report(), [exc(owner="")], TODAY)
    assert not r["passed"] and "owner" in r["failures"][0]


def test_string_dates_are_rejected():
    r = vuln_gate.evaluate(report(), [exc(expires="2027-01-15")], TODAY)
    assert not r["passed"]


def test_stale_exception_is_a_warning():
    """DEP-08: exception that matches nothing -> warning, not failure."""
    r = vuln_gate.evaluate(report(), [exc()], TODAY)
    assert r["passed"] and any("stale" in w for w in r["warnings"])


def test_fixable_high_is_reported_as_warning():
    """DEP-07: fixable HIGH -> warning with fixed version."""
    r = vuln_gate.evaluate(report(("CVE-5", "libpam0g", "HIGH", "1.5.2-6+deb12u3", "fixed")), [], TODAY)
    assert r["passed"] and "1.5.2-6+deb12u3" in r["warnings"][0]


def test_secret_in_image_blocks():
    """DEP-07."""
    r = vuln_gate.evaluate(report(secrets=[{"RuleID": "github-pat", "StartLine": 3}]), [], TODAY)
    assert not r["passed"] and "secret" in r["failures"][0]


def test_markdown_lists_counts_and_blockers():
    r = vuln_gate.evaluate(report(("CVE-1", "libx", "CRITICAL", "2.0", "fixed")), [], TODAY)
    md = vuln_gate.markdown(r)
    assert "FAILED" in md and "| CRITICAL | 1 | 1 |" in md and "CVE-1" in md


def test_repository_exceptions_file_is_valid_today():
    """The committed exceptions file parses and every entry is within the rules."""
    import tomllib
    root = Path(__file__).resolve().parents[2]
    entries = tomllib.loads((root / "security/vulnerability-exceptions.toml").read_text())["exception"]
    usable, errors = vuln_gate.check_exceptions(entries, TODAY)
    assert not errors and len(usable) == len(entries)
