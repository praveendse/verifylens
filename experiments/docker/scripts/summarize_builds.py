"""results/build/*.json -> results/build/summary.{json,csv}. 'warm' uses reps 1-5 only
(rep 6 restored the original image after the dependency builds: export, not a no-change build).
net_s = summed time of RUN steps that download (npm ci, pip, playwright, apt, Node fetch)."""
import csv, glob, json, statistics as st
rows = {}
for f in sorted(glob.glob("results/build/*-*-*.json")):
    d = json.load(open(f))
    if d["rc"] != 0 or (d["mode"] == "warm" and d["rep"] == 6) or not isinstance(d["rep"], int) or d["mode"] in ("warm-fixchown", "opt1", "opt2"):
        continue
    net = sum(s["seconds"] or 0 for s in d["steps"] if s["network"] and not s["cached"])
    rows.setdefault((d["candidate"], d["mode"]), []).append((d["seconds"], net))
out = []
for (c, m), v in sorted(rows.items()):
    t = [x[0] for x in v]; n = [x[1] for x in v]
    out.append({"candidate": c, "mode": m, "n": len(t), "median_s": round(st.median(t), 1), "min_s": round(min(t), 1),
                "max_s": round(max(t), 1), "spread_s": round(max(t) - min(t), 1), "median_network_steps_s": round(st.median(n), 1),
                "median_non_network_s": round(st.median([a - b for a, b in v]), 1)})
json.dump(out, open("results/build/summary.json", "w"), indent=1)
with open("results/build/summary.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
for r in out:
    print(f'{r["candidate"]} {r["mode"]:5} n={r["n"]} median={r["median_s"]:7.1f} [{r["min_s"]}-{r["max_s"]}] net={r["median_network_steps_s"]:6.1f} other={r["median_non_network_s"]:6.1f}')
