"""Generate docs/images/benchmark.svg and benchmark.png (Docker design benchmark).

Run from the project root:  python docs/images/benchmark.py
Values: medians from the Docker architecture evaluation (2026-12-01, laptop),
branch experiment/docker-architecture: experiments/docker/evaluation.md (section F)
and results/mcda.json (weighted total, baseline weights; security criterion score).
The design in use is drawn in blue, the others in gray.
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent
FONT = "system-ui, -apple-system, Segoe UI, Noto Sans, Arial, sans-serif"
INK, MUTED, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
ACCENT, OTHER = "#257de0", "#c2c2c2"

# Same row order in every panel: ranked by weighted score.
DESIGNS = [
    ("c", "C  Two-stage (in use)"),
    ("d", "D  Three-stage"),
    ("a", "A  Single-stage"),
    ("e", "E  Two containers"),
    ("b", "B  Previous setup"),
]
PANELS = [  # title, direction, values, format
    ("Weighted score", "higher is better",
     {"c": 93.58, "d": 93.07, "a": 90.14, "e": 81.61, "b": 71.64}, "{:.1f}"),
    ("Security score", "higher is better",
     {"c": 88.0, "d": 88.0, "a": 88.0, "e": 78.75, "b": 38.0}, "{:.0f}"),
    ("Image size (GB)", "lower is better",
     {"c": 1.46, "d": 1.46, "a": 1.46, "e": 1.55, "b": 2.07}, "{:.2f}"),
    ("Rebuild after a frontend change (s)", "lower is better",
     {"c": 8.6, "d": 9.2, "a": 77.9, "e": 9.9, "b": 10.6}, "{:.1f}"),
    ("Start to healthy (s)", "lower is better",
     {"c": 5.49, "d": 5.49, "a": 5.49, "e": 11.05, "b": 5.49}, "{:.1f}"),
    ("Throughput, 8 users (req/s)", "higher is better",
     {"c": 242, "d": 242, "a": 243, "e": 295, "b": 241}, "{:.0f}"),
]

LABEL_W, PLOT_W, GAP = 175, 250, 40
ROW, BAR = 28, 16
TOP, PANEL_H = 78, 40 + 5 * ROW + 26
COLS = 3
W = LABEL_W + COLS * PLOT_W + (COLS - 1) * GAP + 30
H = TOP + 2 * PANEL_H + 34
out: list[str] = []


def text(x, y, s, size=12, fill=INK, weight=400, anchor="start"):
    out.append(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" font-weight="{weight}" '
               f'text-anchor="{anchor}">{s}</text>')


def bar(x0, y, length, color):
    """Bar from the baseline x0, 4px rounded data end, square at the baseline."""
    if length <= 0:
        return
    r = min(4, length)
    out.append(f'<path d="M{x0:.1f} {y:.1f} H{x0 + length - r:.1f} Q{x0 + length:.1f} {y:.1f} {x0 + length:.1f} '
               f'{y + r:.1f} V{y + BAR - r:.1f} Q{x0 + length:.1f} {y + BAR:.1f} {x0 + length - r:.1f} '
               f'{y + BAR:.1f} H{x0:.1f} Z" fill="{color}"/>')


text(20, 30, "Docker design benchmark", size=18, weight=700)
text(20, 52, "Five designs compared on the same laptop (medians, 2026-12-01). "
             "Blue: the design running in production.", size=12.5, fill=MUTED)

for i, (title, direction, values, fmt) in enumerate(PANELS):
    row, col = divmod(i, COLS)
    px = LABEL_W + col * (PLOT_W + GAP)
    py = TOP + row * PANEL_H
    text(px, py + 14, title, size=13, weight=700)
    text(px, py + 31, direction, size=11.5, fill=MUTED)
    top = py + 42
    scale = (PLOT_W - 48) / max(values.values())
    out.append(f'<line x1="{px}" y1="{top - 4}" x2="{px}" y2="{top + 5 * ROW - 6}" stroke="{AXIS}" stroke-width="1"/>')
    for j, (key, name) in enumerate(DESIGNS):
        y = top + j * ROW
        if col == 0:
            text(20, y + 12.5, name, size=12.5, fill=INK if key == "c" else MUTED, weight=700 if key == "c" else 400)
        length = values[key] * scale
        bar(px, y, length, ACCENT if key == "c" else OTHER)
        text(px + length + 6, y + 12.5, fmt.format(values[key]), size=12, fill=INK if key == "c" else MUTED,
             weight=700 if key == "c" else 400)

text(20, H - 12, "Weighted score: security 35, reliability 25, maintainability 15, runtime 10, build 10, image 5. "
                 "Full report: experiments/docker/evaluation.md (branch experiment/docker-architecture).",
     size=11, fill=MUTED)

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
       f'font-family="{FONT}" role="img" aria-label="Docker design benchmark">'
       f'<rect width="{W}" height="{H}" fill="#ffffff"/>' + "".join(out) + "</svg>")
(HERE / "benchmark.svg").write_text(svg, encoding="utf-8")

if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(device_scale_factor=2, viewport={"width": W, "height": H})
        page.set_content(f'<html><body style="margin:0;background:#fff">{svg}</body></html>')
        page.locator("svg").screenshot(path=str(HERE / "benchmark.png"))
        browser.close()
