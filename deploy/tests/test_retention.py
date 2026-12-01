"""Unit tests for the retention policy (deploy/ci/retention.py) and reference
parsing (deploy/ci/registry.py). Spec: DEP-21, DEP-23."""
import datetime as dt
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
import registry  # noqa: E402
import retention  # noqa: E402

NOW = dt.datetime(2026, 12, 1, 12, tzinfo=dt.timezone.utc)


def v(n, tags, age_days=10):
    return {"id": n, "digest": f"sha256:{n:064x}", "tags": tags, "created": NOW - dt.timedelta(days=age_days)}


def deployed(n, run, attempt=1, age_days=10):
    return v(n, [f"sha-abc{n}-run-{run}-1", f"deployed-run-{run}-{attempt}"], age_days)


def test_keeps_newest_five_successful():
    """DEP-21."""
    vs = [deployed(i, 100 + i) for i in range(1, 8)]
    p = retention.plan(vs, keep=5, grace_days=3, protect=set(), now=NOW)
    kept = {d for d in p["keep"]}
    assert kept == {vs[i]["digest"] for i in range(2, 7)}
    assert {x["digest"] for x in p["delete"]} == {vs[0]["digest"], vs[1]["digest"]}


def test_order_is_by_deploy_run_not_creation():
    """A rollback redeploy of an old image makes it the newest successful version."""
    old = deployed(1, 100)
    old["tags"].append("deployed-run-900-1")
    vs = [old] + [deployed(i, 100 + i) for i in range(2, 8)]
    p = retention.plan(vs, keep=5, grace_days=3, protect=set(), now=NOW)
    assert p["keep"][old["digest"]] == "newest successful"


def test_undeployed_kept_during_grace_then_deleted():
    """DEP-21: never-deployed versions are kept 3 days, then deleted."""
    young, old = v(1, ["sha-x-run-1-1"], age_days=1), v(2, ["sha-y-run-2-1"], age_days=4)
    p = retention.plan([young, old, deployed(3, 300)], keep=5, grace_days=3, protect=set(), now=NOW)
    assert young["digest"] in p["keep"] and [x["digest"] for x in p["delete"]] == [old["digest"]]


def test_protected_digest_is_never_deleted():
    """DEP-23: running / rollback image."""
    vs = [deployed(i, 100 + i) for i in range(1, 8)]
    p = retention.plan(vs, keep=5, grace_days=3, protect={vs[0]["digest"]}, now=NOW)
    assert vs[0]["digest"] in p["keep"] and vs[0] not in p["delete"]


def test_untagged_versions_are_never_deleted():
    """DEP-23: on GHCR these can be children of a kept image index."""
    child = v(1, [], age_days=30)
    p = retention.plan([child, deployed(2, 200)], keep=5, grace_days=3, protect=set(), now=NOW)
    assert child["digest"] in p["keep"]


def test_protected_but_missing_is_reported():
    p = retention.plan([deployed(1, 100)], keep=5, grace_days=3, protect={"sha256:" + "f" * 64}, now=NOW)
    assert p["protected_not_found"] == ["sha256:" + "f" * 64]


def test_keep_must_be_positive():
    """DEP-23: never a plan that deletes every successful version."""
    with pytest.raises(retention.PolicyError):
        retention.plan([deployed(1, 100)], keep=0, grace_days=3, protect=set(), now=NOW)


def test_attempt_breaks_ties_within_a_run():
    a1, a2 = deployed(1, 500, attempt=1), deployed(2, 500, attempt=2)
    p = retention.plan([a1, a2], keep=1, grace_days=0, protect=set(), now=NOW)
    assert list(p["keep"]) == [a2["digest"]]


def test_empty_registry_is_fine():
    p = retention.plan([], keep=5, grace_days=3, protect=set(), now=NOW)
    assert p["delete"] == [] and p["keep"] == {}


@pytest.mark.parametrize("ref,expected", [
    ("ghcr.io/owner/verifylens:sha-abc-run-1-1", ("ghcr.io", "owner/verifylens", "sha-abc-run-1-1")),
    ("ghcr.io/owner/verifylens@sha256:" + "a" * 64, ("ghcr.io", "owner/verifylens", "sha256:" + "a" * 64)),
    ("127.0.0.1:5000/vlx/verifylens:inputs-1", ("127.0.0.1:5000", "vlx/verifylens", "inputs-1")),
    ("127.0.0.1:5000/vlx/verifylens", ("127.0.0.1:5000", "vlx/verifylens", "")),
])
def test_split_ref(ref, expected):
    assert registry.split_ref(ref) == expected


def test_split_ref_needs_registry_host():
    with pytest.raises(registry.RegistryError):
        registry.split_ref("verifylens:latest")
