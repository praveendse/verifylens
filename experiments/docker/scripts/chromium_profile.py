"""Controlled Chromium workload (no network): launch, render a saved Wikipedia article
(read from stdin), run the app's own infobox/lead-image JS, close. Repeats N times.
    docker exec -i -w /app/backend <ctr> python -c "$(cat chromium_profile.py)" N < eiffel.html
"""
import json
import statistics
import sys
import time

sys.path.insert(0, "/app/backend")
from playwright.sync_api import sync_playwright  # noqa: E402

from app.services.wikipedia_service import PICK_LEAD_IMAGE_JS  # noqa: E402

html = sys.stdin.read()
n = int(sys.argv[1]) if len(sys.argv) > 1 else 5
runs = []
with sync_playwright() as p:
    for _ in range(n):
        t0 = time.perf_counter()
        browser = p.chromium.launch(headless=True)
        t1 = time.perf_counter()
        page = browser.new_page()
        page.route("**/*", lambda r: r.abort() if r.request.url.startswith("http") else r.continue_())
        page.set_content(html, wait_until="domcontentloaded")
        rows = page.locator("table.infobox tr").count()
        pick = page.locator("table.infobox").first.evaluate(PICK_LEAD_IMAGE_JS)
        paragraphs = len(page.locator("#mw-content-text p").all_inner_texts())
        browser.close()
        t2 = time.perf_counter()
        runs.append({"launch_s": round(t1 - t0, 3), "total_s": round(t2 - t0, 3), "rows": rows, "paras": paragraphs, "img": bool(pick)})
tot = [r["total_s"] for r in runs]
print(json.dumps({"n": n, "median_total_s": round(statistics.median(tot), 3), "min": min(tot), "max": max(tot),
                  "median_launch_s": round(statistics.median(r["launch_s"] for r in runs), 3), "check": runs[0]}))
