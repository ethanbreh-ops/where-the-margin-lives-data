"""Chart for docs/when_agents_are_wrong.md: holdout lift of each review rule.

  python snapshots/review_rule/chart.py
Reads data/review_rule/holdout.json. Writes data/review_rule/chart.csv and
docs/when_agents_are_wrong.svg. Standard library only.
"""

import csv
import io
import json

from review_rule import D, OUT, ROOT

LABELS = {"cost": "Run cost", "total": "Total tokens", "calls": "Number of calls",
          "output": "Output tokens", "first_input": "First-call input"}
INK, MUTED, GRID, ACCENT, GREY = "#0b0b0b", "#52514e", "#e1e0d9", "#2a78d6", "#898781"
W, H, LEFT, RIGHT, TOP, STEP = 760, 372, 150, 600, 104, 44
LO, HI = -5, 30


def rows():
    h = json.loads((OUT / "holdout.json").read_text(encoding="utf-8"))
    ends = lambda v: v if isinstance(v, list) else [v, v]  # noqa: E731
    out = []
    for key, name in LABELS.items():
        lo, hi = ends(h["pooled"][key])
        out.append({"rule": name, "lift_low": lo, "lift_high": hi,
                    "ci_low": h["pooled_ci"][key][0], "ci_high": h["pooled_ci"][key][1]})
    return out


def x(v):
    return round(LEFT + (v - LO) / (HI - LO) * (RIGHT - LEFT), 1)


def svg(data):
    bottom = TOP + STEP * len(data) - 8
    text = lambda px, py, s, fill=MUTED, size=13, extra="": (  # noqa: E731
        f'<text x="{px}" y="{py}" fill="{fill}" font-size="{size}" {extra}>{s}</text>')
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
         'font-family="system-ui, -apple-system, Segoe UI, sans-serif" role="img" '
         'aria-label="Extra wrong answers picked per 100 checks, by ranking rule">',
         f'<rect width="{W}" height="{H}" fill="#fcfcfb"/>',
         text(20, 30, "Picking the costliest 20% surfaces more wrong answers. So do total tokens.",
              INK, 17, 'font-weight="600"'),
         text(20, 52, "Extra wrong answers picked per 100 checks, compared with picking at random. "
                      "Average of three test runs."),
         text(20, 70, "Dot = estimate (midpoint of best and worst case for one missing result), line = 90% interval.")]
    for v in range(LO, HI + 1, 5):
        p.append(f'<line x1="{x(v)}" x2="{x(v)}" y1="{TOP - 8}" y2="{bottom}" '
                 f'stroke="{MUTED if v == 0 else GRID}" stroke-width="1"/>')
        p.append(text(x(v), bottom + 18, f"{v:+d}" if v else "0", size=12, extra='text-anchor="middle"'))
    p.append(f'<line x1="{x(D)}" x2="{x(D)}" y1="{TOP - 8}" y2="{bottom}" stroke="{INK}" '
             'stroke-width="1.5" stroke-dasharray="4 3"/>')
    p.append(text(x(D), bottom + 38, "minimum useful, set in advance", INK, 12, 'text-anchor="middle"'))
    for i, r in enumerate(data):
        y, main = TOP + 14 + STEP * i, r["rule"] == "Run cost"
        color, mid = ACCENT if main else GREY, (r["lift_low"] + r["lift_high"]) / 2
        p.append(text(LEFT - 14, y + 5, r["rule"], INK, 14,
                      'text-anchor="end"' + (' font-weight="600"' if main else "")))
        p.append(f'<line x1="{x(r["ci_low"])}" x2="{x(r["ci_high"])}" y1="{y}" y2="{y}" '
                 f'stroke="{color}" stroke-width="2" stroke-linecap="round"/>')
        p.append(f'<circle cx="{x(mid)}" cy="{y}" r="6" fill="{color}" stroke="#fcfcfb" stroke-width="2"/>')
        p.append(text(RIGHT + 16, y + 5, f'{mid:.0f} ({r["ci_low"]:.0f} to {r["ci_high"]:.0f})'.replace("-", "−"),
                      INK, 14, 'font-weight="600"' if main else ""))
    return "\n".join(p + ["</svg>", ""])


def main():
    data = rows()
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(data[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(data)
    (OUT / "chart.csv").write_bytes(buf.getvalue().encode("utf-8"))
    (ROOT / "docs" / "when_agents_are_wrong.svg").write_bytes(svg(data).encode("utf-8"))


if __name__ == "__main__":
    main()
