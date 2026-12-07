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


def sig(subject, n, age_days=10, suffix=""):
    """A Cosign signature version: tag sha256-<subject hex>[.sig] (DEP-26)."""
    return v(n, [f"sha256-{subject['digest'].removeprefix('sha256:')}{suffix}"], age_days)


def test_signature_follows_a_kept_image():
    """DEP-32: a kept image keeps its signature, even past the grace period."""
    img = deployed(1, 100)
    s = sig(img, 900, age_days=30)
    p = retention.plan([img, s], keep=5, grace_days=3, protect=set(), now=NOW)
    assert s["digest"] in p["keep"] and p["delete"] == []


def test_signature_is_deleted_with_its_image():
    """DEP-32: no grace period for the signature of a deleted image."""
    vs = [deployed(i, 100 + i) for i in range(1, 8)]
    sigs = [sig(x, 900 + i, age_days=0) for i, x in enumerate(vs)]
    p = retention.plan(vs + sigs, keep=5, grace_days=3, protect=set(), now=NOW)
    deleted = {x["digest"] for x in p["delete"]}
    assert deleted == {vs[0]["digest"], vs[1]["digest"], sigs[0]["digest"], sigs[1]["digest"]}


def test_signature_of_a_protected_or_young_image_is_kept():
    """DEP-32 with DEP-23 and the grace period."""
    vs = [deployed(i, 100 + i) for i in range(1, 8)]
    young = v(50, ["sha-new-run-1-1"], age_days=1)
    sigs = [sig(vs[0], 901), sig(young, 902)]
    p = retention.plan(vs + [young] + sigs, keep=5, grace_days=3, protect={vs[0]["digest"]}, now=NOW)
    assert all(s["digest"] in p["keep"] for s in sigs)


def test_orphan_signature_is_deleted():
    """DEP-32: the signed image no longer exists."""
    gone = v(77, ["sha-gone"])
    s = sig(gone, 901, age_days=0)
    p = retention.plan([deployed(1, 100), s], keep=5, grace_days=3, protect=set(), now=NOW)
    assert [x["digest"] for x in p["delete"]] == [s["digest"]]


def test_signatures_are_not_counted_as_versions():
    """DEP-32: keep=5 still keeps five images when signatures are present."""
    vs = [deployed(i, 100 + i) for i in range(1, 8)]
    sigs = [sig(x, 900 + i) for i, x in enumerate(vs)]
    p = retention.plan(vs + sigs, keep=5, grace_days=3, protect=set(), now=NOW)
    kept_images = {d for d in p["keep"] if d in {x["digest"] for x in vs}}
    assert len(kept_images) == 5


def test_legacy_sig_suffix_is_a_signature_too():
    """DEP-32: older Cosign versions store sha256-<hex>.sig."""
    vs = [deployed(i, 100 + i) for i in range(1, 8)]
    old_sig = sig(vs[0], 901, age_days=0, suffix=".sig")
    p = retention.plan(vs + [old_sig], keep=5, grace_days=3, protect=set(), now=NOW)
    assert old_sig["digest"] in {x["digest"] for x in p["delete"]}


@pytest.mark.parametrize("tag,subject", [
    ("sha256-" + "a" * 64, "sha256:" + "a" * 64),
    ("sha256-" + "b" * 64 + ".sig", "sha256:" + "b" * 64),
    ("sha256-" + "c" * 64 + ".att", "sha256:" + "c" * 64),
    ("sha-abc-run-1-1", None),
    ("sha256-" + "a" * 63, None),
    ("deployed-run-1-1", None),
])
def test_signature_subject(tag, subject):
    """DEP-32: which tags are Cosign signatures, and of which image."""
    assert retention.signature_subject(tag) == subject
