#!/usr/bin/env python3
"""
Build a standalone HTML histogram of every daily puzzle's score.

Reads mmdd_slot_scores.csv and writes scripts/output/score_histogram.html:
one block per puzzle stacked by score, hover for date and title, title search,
1- or 2-point bins, and a sortable table. replace_lowest.py rebuilds it after
every replacement.

Usage:
    python scripts/build_score_histogram.py
    explorer.exe "$(wslpath -w scripts/output/score_histogram.html)"   # open from WSL
"""

import csv
import json
from datetime import date
from pathlib import Path

SCRIPT_DIR = Path(__file__).parent
SLOT_SCORES_CSV = SCRIPT_DIR / "output" / "mmdd_slot_scores.csv"
TEMPLATE = SCRIPT_DIR / "templates" / "score_histogram.html"
OUTPUT_HTML = SCRIPT_DIR / "output" / "score_histogram.html"


def build_score_histogram(slot_scores_csv: Path = SLOT_SCORES_CSV,
                          output_html: Path = OUTPUT_HTML) -> Path:
    with open(slot_scores_csv, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    data = sorted(
        [r["mmdd"], round(float(r["total_score"] or 0), 1), r["title"]] for r in rows
    )
    # Escape "</" so a title can never close the inline <script>
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = (TEMPLATE.read_text(encoding="utf-8")
            .replace("__DATA__", payload)
            .replace("__SNAP__", date.today().isoformat()))
    output_html.write_text(html, encoding="utf-8")
    return output_html


if __name__ == "__main__":
    out = build_score_histogram()
    print(f"Wrote {out}")
