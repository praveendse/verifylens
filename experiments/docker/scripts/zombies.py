"""Count zombie processes by (name, parent pid) inside the container."""
import collections
import json
from pathlib import Path
c = collections.Counter()
total = 0
for st in Path("/proc").glob("[0-9]*/stat"):
    try:
        t = st.read_text()
    except OSError:
        continue
    total += 1
    comm = t[t.index("(") + 1:t.rindex(")")]
    s = t.rsplit(")", 1)[1].split()
    if s[0] == "Z":
        c[f"{comm} (ppid {s[1]})"] += 1
print(json.dumps({"processes": total, "zombies": sum(c.values()), "by_name": dict(c)}))
