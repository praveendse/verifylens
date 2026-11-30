"""Sample cgroup v2 stats of containers until SIGTERM/SIGINT, then print a summary.

    python cgstat.py <out.json> <container-id> [<container-id> ...]

memory.current (incl. page cache), CPU from cpu.stat usage_usec, pids.current.
For several containers (candidate E) values are summed per sample.
"""
import json
import signal
import sys
import time
from pathlib import Path

out, ids = sys.argv[1], sys.argv[2:]
dirs = [Path(f"/sys/fs/cgroup/system.slice/docker-{i}.scope") for i in ids]


def read(d, f):
    try:
        return (d / f).read_text()
    except OSError:
        return ""


def sample():
    mem = sum(int(read(d, "memory.current") or 0) for d in dirs)
    anon = 0
    for d in dirs:
        for line in read(d, "memory.stat").splitlines():
            if line.startswith("anon "):
                anon += int(line.split()[1])
    cpu = sum(int(next((l.split()[1] for l in read(d, "cpu.stat").splitlines() if l.startswith("usage_usec")), 0)) for d in dirs)
    pids = sum(int(read(d, "pids.current") or 0) for d in dirs)
    return time.monotonic(), mem, anon, cpu, pids


stop = False


def handler(*_):
    global stop
    stop = True


signal.signal(signal.SIGTERM, handler)
signal.signal(signal.SIGINT, handler)
rows = []
while not stop:
    rows.append(sample())
    time.sleep(0.25)
rows.append(sample())
t0, t1 = rows[0][0], rows[-1][0]
cpu_s = (rows[-1][3] - rows[0][3]) / 1e6
MB = 1024 * 1024
res = {
    "seconds": round(t1 - t0, 2), "samples": len(rows),
    "mem_avg_mb": round(sum(r[1] for r in rows) / len(rows) / MB, 1),
    "mem_max_mb": round(max(r[1] for r in rows) / MB, 1),
    "anon_avg_mb": round(sum(r[2] for r in rows) / len(rows) / MB, 1),
    "anon_max_mb": round(max(r[2] for r in rows) / MB, 1),
    "cpu_seconds": round(cpu_s, 2), "cpu_cores_avg": round(cpu_s / (t1 - t0), 3) if t1 > t0 else None,
    "pids_max": max(r[4] for r in rows),
    "memory_peak_since_start_mb": round(sum(int(read(d, "memory.peak") or 0) for d in dirs) / MB, 1),
    "pids_peak_since_start": sum(int(read(d, "pids.peak") or 0) for d in dirs),
}
json.dump(res, open(out, "w"), indent=1)
print(json.dumps(res))
