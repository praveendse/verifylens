"""BuildKit --progress=plain log -> JSON list of steps with durations (RUN steps that
download npm/pip/apt/Chromium are tagged so download-heavy time can be separated)."""
import json
import re
import sys

names, done, cached = {}, {}, set()
for line in open(sys.argv[1], errors="replace"):
    m = re.match(r"#(\d+) (\[.*)$", line.rstrip())
    if m and m.group(1) not in names:
        names[m.group(1)] = m.group(2)[:140]
    m = re.match(r"#(\d+) DONE ([\d.]+)s", line)
    if m:
        done[m.group(1)] = float(m.group(2))
    m = re.match(r"#(\d+) CACHED", line)
    if m:
        cached.add(m.group(1))
NET = re.compile(r"npm ci|pip install|playwright install|apt-get|nodejs\.org|urllib", re.I)
steps = [{"step": names[k], "seconds": done.get(k), "cached": k in cached, "network": bool(NET.search(names[k]))}
         for k in sorted(names, key=int) if names[k].startswith("[")]
print(json.dumps(steps))
