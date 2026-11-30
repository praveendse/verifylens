"""Closed-loop HTTP load generator (no external tools needed).

    python loadgen.py <base_url> <token> --concurrency 8 --seconds 20 --warmup 5 --out run.json

Each worker loops over a fixed mix of controlled endpoints (no Wikipedia/Gemini):
health, UI index, one JS asset, /auth/me (JWT check), /history (SQLite read, 50 rows),
/history/stats (aggregate). Records per-request latency; prints a JSON summary.
"""
import argparse
import asyncio
import json
import re
import statistics
import time

import httpx

p = argparse.ArgumentParser()
p.add_argument("base")
p.add_argument("token")
p.add_argument("--concurrency", type=int, default=8)
p.add_argument("--seconds", type=float, default=20)
p.add_argument("--warmup", type=float, default=5)
p.add_argument("--out")
a = p.parse_args()

base = a.base.rstrip("/")
auth = {"Authorization": f"Bearer {a.token}"}


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else None


async def main():
    limits = httpx.Limits(max_connections=a.concurrency, max_keepalive_connections=a.concurrency)
    async with httpx.AsyncClient(timeout=30, limits=limits) as c:
        index = (await c.get(base + "/")).text
        asset = re.findall(r'/assets/[^"]+\.js', index)[0]
        mix = [("health", "/api/v1/health", None), ("index", "/", None), ("asset", asset, None),
               ("me", "/api/v1/auth/me", auth), ("history", "/api/v1/history?limit=50", auth),
               ("stats", "/api/v1/history/stats", auth)]
        lat = {name: [] for name, *_ in mix}
        errors = {name: 0 for name, *_ in mix}
        state = {"record": False, "stop": False}

        async def worker(i):
            k = i
            while not state["stop"]:
                name, path, hdr = mix[k % len(mix)]
                k += 1
                t0 = time.perf_counter()
                try:
                    r = await c.get(base + path, headers=hdr)
                    ok = r.status_code == 200
                    await r.aread()
                except httpx.HTTPError:
                    ok = False
                dt = (time.perf_counter() - t0) * 1000
                if state["record"]:
                    lat[name].append(dt)
                    if not ok:
                        errors[name] += 1

        tasks = [asyncio.create_task(worker(i)) for i in range(a.concurrency)]
        await asyncio.sleep(a.warmup)
        state["record"] = True
        t_start = time.perf_counter()
        await asyncio.sleep(a.seconds)
        state["record"] = False
        elapsed = time.perf_counter() - t_start
        state["stop"] = True
        await asyncio.gather(*tasks)

    allv = [x for v in lat.values() for x in v]
    n = len(allv)
    nerr = sum(errors.values())
    res = {
        "concurrency": a.concurrency, "seconds": round(elapsed, 2), "requests": n, "errors": nerr,
        "error_rate": round(nerr / n, 5) if n else None, "rps": round(n / elapsed, 1),
        "p50_ms": round(statistics.median(allv), 2) if allv else None, "p95_ms": round(pct(allv, 0.95), 2) if allv else None,
        "p99_ms": round(pct(allv, 0.99), 2) if allv else None,
        "per_endpoint": {k: {"n": len(v), "errors": errors[k], "p50_ms": round(statistics.median(v), 2) if v else None,
                             "p95_ms": round(pct(v, 0.95), 2) if v else None} for k, v in lat.items()},
    }
    print(json.dumps(res))
    if a.out:
        with open(a.out, "w") as f:
            json.dump(res, f, indent=1)

asyncio.run(main())
