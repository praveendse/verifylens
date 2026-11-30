"""results/bench/<cand>/ -> results/bench/summary.{json,csv}"""
import csv, glob, json, os, statistics as st
out = []
for c in "abcde":
    d = f"results/bench/{c}"
    if not os.path.isdir(d):
        continue
    row = {"candidate": c}
    idle = json.load(open(f"{d}/idle.json"))
    row["idle_mem_mb"] = idle["mem_avg_mb"]; row["idle_anon_mb"] = idle["anon_avg_mb"]; row["idle_cpu_cores"] = idle["cpu_cores_avg"]
    for lvl in ("c1", "c8", "c32"):
        runs = [json.load(open(f)) for f in sorted(glob.glob(f"{d}/{lvl}-[0-9].json"))]
        stats = [json.load(open(f)) for f in sorted(glob.glob(f"{d}/{lvl}-[0-9].stats.json"))]
        rps = [r["rps"] for r in runs]; p95 = [r["p95_ms"] for r in runs]; p50 = [r["p50_ms"] for r in runs]
        row.update({f"{lvl}_n": len(runs), f"{lvl}_rps_med": st.median(rps), f"{lvl}_rps_min": min(rps), f"{lvl}_rps_max": max(rps),
                    f"{lvl}_p50_med": st.median(p50), f"{lvl}_p95_med": st.median(p95), f"{lvl}_p95_min": min(p95), f"{lvl}_p95_max": max(p95),
                    f"{lvl}_errors": sum(r["errors"] for r in runs),
                    f"{lvl}_mem_max_mb": max(s["mem_max_mb"] for s in stats), f"{lvl}_cpu_cores_med": st.median(s["cpu_cores_avg"] for s in stats)})
    ch = json.load(open(f"{d}/chromium.stats.json"))
    row.update({"chromium_mem_max_mb": ch["mem_max_mb"], "chromium_anon_max_mb": ch["anon_max_mb"], "chromium_pids_max": ch["pids_max"],
                "chromium_cpu_s": ch["cpu_seconds"], "peak_since_start_mb": ch["memory_peak_since_start_mb"],
                "pids_peak_since_start": ch["pids_peak_since_start"]})
    row["host_before"] = json.load(open(f"{d}/host-before.json")); row["host_after"] = json.load(open(f"{d}/host-after.json"))
    out.append(row)
json.dump(out, open("results/bench/summary.json", "w"), indent=1)
flat = [{k: v for k, v in r.items() if not isinstance(v, dict)} for r in out]
with open("results/bench/summary.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(flat[0])); w.writeheader(); w.writerows(flat)
for r in out:
    print(f'{r["candidate"]}: idle {r["idle_mem_mb"]}MB(anon {r["idle_anon_mb"]}) | c8 rps {r["c8_rps_med"]} [{r["c8_rps_min"]}-{r["c8_rps_max"]}] p50 {r["c8_p50_med"]} p95 {r["c8_p95_med"]} [{r["c8_p95_min"]}-{r["c8_p95_max"]}] err {r["c8_errors"]} mem {r["c8_mem_max_mb"]} cpu {r["c8_cpu_cores_med"]}'
          f' | c1 rps {r["c1_rps_med"]} p95 {r["c1_p95_med"]} | c32 rps {r["c32_rps_med"]} p95 {r["c32_p95_med"]} err {r["c32_errors"]}'
          f' | chromium mem {r["chromium_mem_max_mb"]} anon {r["chromium_anon_max_mb"]} pids {r["chromium_pids_max"]} peak {r["peak_since_start_mb"]} | host {r["host_before"]["mem_available_mb"]}MB swap {r["host_before"]["swap_used_mb"]}')
