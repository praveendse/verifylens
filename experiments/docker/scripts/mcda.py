"""Weighted decision matrix exactly as pre-registered in scoring-rules.md.

    python mcda.py results/mcda-inputs.json > results/mcda.json

Inputs are measured values (see the "source" fields in the inputs file). Ratio metrics
use min/this (lower is better) or this/max (higher is better). Tie rule: values within
5 % (or within the measured spread, when provided) of the best count as the best.
"""
import json
import sys

inp = json.load(open(sys.argv[1]))
C = inp["candidates"]
ids = list(C)


def ratio(metric, lower_better=True, spread=None):
    vals = {c: C[c][metric] for c in ids if C[c].get(metric) is not None}
    best = min(vals.values()) if lower_better else max(vals.values())
    out = {}
    for c, v in vals.items():
        tol = max(0.05 * best, spread.get(c, 0) if spread else 0)
        if abs(v - best) <= tol:
            out[c] = 1.0
        else:
            out[c] = best / v if lower_better else v / best
    return out


def security(c):
    d = C[c]
    s = 15 * d["S1_runtime_cannot_modify"] + 10 * d["S2_read_only"] + 10 * d["S3_cap_drop_all"]
    s += 5 * d["S4_no_new_privs"] + 5 * d["S5_pids_limit"]
    s += 7.5 * d["S6_npm_nonroot"] + 7.5 * d["S6_pip_no_root_code"] + 10 * d["S7_digest_pinned"]
    s += max(0, 20 - 5 * d["S8_fixable_critical"] - 2 * d["S8_fixable_high"])
    s += 5 * d["S9_loopback_only"]
    s += 5 * ratio("S10_os_packages")[c]
    return s


def reliability(c):
    d = C[c]
    r = 60 * d["R1_functional_pass_fraction"] + 15 * ratio("R2_time_to_healthy_s")[c]
    r += 10 * d["R3_graceful_stop"] + {"unchanged": 15, "small": 10, "major": 0}[d["R4_deploy_rollback"]]
    return r


def maintainability(c):
    d = C[c]
    m = 30 * ratio("M1_config_lines")[c] + {1: 25, 2: 12}[d["M2_containers"]]
    m += {"none": 20, "minor": 10, "major": 0}[d["M3_deploy_changes"]]
    m += 5 * d["M4_oci_labels"] + 5 * d["M4_bounded_logs"] + 5 * d["M4_healthcheck"] + 10 * d["M5_debuggability"]
    return m


def runtime(c):
    return 40 * ratio("P1_p95_ms")[c] + 30 * ratio("P2_rps", lower_better=False)[c] + 30 * ratio("P3_memory_mb")[c]


def build(c):
    sp = {k: C[k].get("B_spread", {}) for k in ids}
    def r(m):
        return ratio(m, spread={k: sp[k].get(m, 0) for k in ids})[c]
    return 40 * r("B1_cold_s") + 25 * r("B2_fe_s") + 25 * r("B3_be_s") + 10 * r("B4_nochange_s")


def image(c):
    return 70 * ratio("I1_storage_mb")[c] + 30 * ratio("I2_layers")[c]


FUNCS = {"security": security, "reliability": reliability, "maintainability": maintainability,
         "runtime": runtime, "build": build, "image": image}
WEIGHTS = {
    "baseline": [35, 25, 15, 10, 10, 5],
    "security_focused": [50, 25, 10, 5, 5, 5],
    "performance_focused": [25, 20, 10, 25, 15, 5],
    "maintainability_focused": [25, 25, 35, 5, 5, 5],
    "resource_constrained": [25, 20, 15, 20, 5, 15],
    "equal": [100 / 6] * 6,
}
scores = {c: {k: round(f(c), 2) for k, f in FUNCS.items()} for c in ids}
totals = {}
for name, w in WEIGHTS.items():
    totals[name] = {c: round(sum(wi * scores[c][k] for wi, k in zip(w, FUNCS)) / 100, 2) for c in ids}
gates = {c: C[c]["gates"] for c in ids}
eligible = [c for c in ids if all(gates[c].values())]
ranking = {n: sorted(eligible, key=lambda c: -t[c]) for n, t in totals.items()}
print(json.dumps({"criterion_scores": scores, "weighted_totals": totals, "gates": gates,
                  "eligible": eligible, "ranking": ranking}, indent=1))
