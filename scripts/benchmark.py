#!/usr/bin/env python3
"""Scaling benchmark (Task 3.3): crawl the same 715 pages with 1, 2 and 4 workers.

    docker compose up -d
    python3 scripts/benchmark.py                   # 1, 2 and 4 workers
    python3 scripts/benchmark.py --workers 1 2 4 6

Writes docs/images/benchmark.csv and the chart docs/images/benchmark.svg.

Uses only the Python standard library (runs with the system python3), docker compose and the
admin command inside the api container. The site is the local test server (`sim`): 55 listing pages
+ 660 recipes, every answer delayed by 200 ms, and a shared rate limit of 10 requests/second.
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def sh(*args: str) -> str:
    return subprocess.run(args, cwd=ROOT, check=True, capture_output=True, text=True).stdout


def active_workers() -> int:
    with urllib.request.urlopen("http://localhost:8000/health", timeout=10) as r:
        return json.load(r).get("active_workers") or 0


def scale(n: int) -> None:
    sh("docker", "compose", "up", "-d", "--no-recreate", "--scale", f"worker={n}", "worker")
    deadline = time.time() + 120
    while time.time() < deadline:
        if active_workers() == n:        # stopped workers' heartbeats expire after ~10 s
            return
        time.sleep(2)
    raise SystemExit(f"never saw exactly {n} active workers")


def run_crawl(site: str) -> dict:
    out = sh("docker", "compose", "exec", "-T", "api", "python", "-m", "scraper.admin",
             "crawl", "start", "--site", site, "--wait")
    return json.loads(out.strip().splitlines()[-1])


def svg_chart(rows: list[dict], path: Path) -> None:
    """Two bar charts side by side (time, pages/min), drawn as plain SVG."""
    w, h, pad, gap = 760, 340, 50, 40
    panel_w = (w - 2 * pad - gap) / 2
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" font-family="sans-serif" '
             f'font-size="13"><rect width="100%" height="100%" fill="white"/>']

    def panel(x0: float, key: str, title: str, color: str, fmt: str) -> None:
        top, bottom = 50, h - 50
        peak = max(r[key] for r in rows) * 1.15
        bw = panel_w / len(rows) * 0.6
        parts.append(f'<text x="{x0 + panel_w / 2}" y="28" text-anchor="middle" '
                     f'font-weight="bold">{title}</text>')
        parts.append(f'<line x1="{x0}" y1="{bottom}" x2="{x0 + panel_w}" y2="{bottom}" stroke="#888"/>')
        for i, r in enumerate(rows):
            cx = x0 + panel_w / len(rows) * (i + 0.5)
            bh = (bottom - top) * r[key] / peak
            parts.append(f'<rect x="{cx - bw / 2}" y="{bottom - bh}" width="{bw}" height="{bh}" '
                         f'fill="{color}"/>')
            parts.append(f'<text x="{cx}" y="{bottom - bh - 6}" text-anchor="middle">'
                         f'{fmt.format(r[key])}</text>')
            parts.append(f'<text x="{cx}" y="{bottom + 18}" text-anchor="middle">{r["workers"]} worker'
                         f'{"s" if r["workers"] > 1 else ""}</text>')

    panel(pad, "seconds", "Crawl time (s)", "#4e79a7", "{:.0f} s")
    panel(pad + panel_w + gap, "pages_per_min", "Throughput (pages/min)", "#59a14f", "{:.0f}")
    parts.append(f'<text x="{w / 2}" y="{h - 10}" text-anchor="middle" fill="#555">'
                 f'{rows[0]["pages"]} pages, 200 ms server latency, shared limit 10 requests/s</text></svg>')
    path.write_text("\n".join(parts))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, nargs="+", default=[1, 2, 4])
    parser.add_argument("--site", default="sim")
    parser.add_argument("--out", default="docs/images/benchmark", help="CSV path without .csv")
    parser.add_argument("--chart", default="docs/images/benchmark.svg")
    args = parser.parse_args()

    rows = []
    for n in args.workers:
        scale(n)
        print(f"{n} worker(s): crawling {args.site}...", flush=True)
        result = run_crawl(args.site)
        pages = result["urls"]["total"]
        row = {"workers": n, "pages": pages, "seconds": result["seconds"],
               "pages_per_min": round(pages / result["seconds"] * 60, 1), "crawl_id": result["crawl_id"]}
        rows.append(row)
        print(f"   {pages} pages in {row['seconds']:.1f} s = {row['pages_per_min']} pages/min", flush=True)

    base = rows[0]["seconds"]
    for r in rows:
        r["speedup"] = round(base / r["seconds"], 2)
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(f"{out}.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    chart = ROOT / args.chart
    chart.parent.mkdir(parents=True, exist_ok=True)
    svg_chart(rows, chart)
    print(f"wrote {out}.csv and {chart}")
    for r in rows:
        print(f"   {r['workers']} worker(s): {r['seconds']:.1f} s, {r['pages_per_min']} pages/min, "
              f"speed-up x{r['speedup']}")


if __name__ == "__main__":
    main()
