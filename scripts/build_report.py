"""Build the report PDF (docs/report.pdf) from docs/report/report.html with headless Chromium.

Runs in the worker image, which already has Playwright and Chromium:

    docker run --rm -v "$PWD/docs":/docs -v "$PWD/scripts":/scripts:ro recipeai-worker \\
        python /scripts/build_report.py
"""

from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

FOOTER = ('<div style="width:100%;font-size:8px;color:#777;padding:0 17mm;display:flex;'
          'justify-content:space-between;font-family:Arial,sans-serif">'
          '<span>RecipeAI, Phase 1 report, Georges Kfoury</span>'
          '<span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>')


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default="/docs/report/report.html")
    parser.add_argument("--out", default="/docs/report.pdf")
    args = parser.parse_args()

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(Path(args.source).resolve().as_uri(), wait_until="networkidle")
        page.pdf(path=args.out, format="A4", print_background=True, display_header_footer=True,
                 header_template="<span></span>", footer_template=FOOTER,
                 margin={"top": "16mm", "bottom": "18mm", "left": "17mm", "right": "17mm"})
        browser.close()
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
