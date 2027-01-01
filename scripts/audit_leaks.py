#!/usr/bin/env python3
"""
ClueChain Leak Auditor

Audits all puzzle JSONs for clue leaks (hidden word appears in its own clue)
and title spoilers (hidden word appears in the title).

Outputs:
    scripts/output/leak_audit.csv   — one row per leak
    scripts/output/leak_summary.csv — one row per puzzle, sorted by worst penalty

Usage:
    python scripts/audit_leaks.py
    python scripts/audit_leaks.py --file assets/data/puzzles/daily/mmdd/0101.json

Requirements:
    - python -m spacy download en_core_web_sm
"""

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Dict, List, Tuple

try:
    import spacy
except ImportError:
    print("Error: Missing spacy. Run: uv pip install spacy")
    sys.exit(1)

# Reuse detection logic from score_paragraphs.py
from score_paragraphs import (
    _clue_word_leaks,
    _get_lemma,
    _load_spacy_model,
    score_title_spoiler,
)

_SCRIPT_DIR = Path(__file__).parent
_OUTPUT_DIR = _SCRIPT_DIR / "output"
_MMDD_DIR = _SCRIPT_DIR.parent / "assets" / "data" / "puzzles" / "daily" / "mmdd"

_AUDIT_CSV = _OUTPUT_DIR / "leak_audit.csv"
_SUMMARY_CSV = _OUTPUT_DIR / "leak_summary.csv"


def audit_puzzle(nlp, filepath: Path, data: Dict) -> Tuple[List[Dict], Dict]:
    """
    Audit a single puzzle for clue leaks and title spoilers.

    Returns:
        (leak_rows, summary_row)
    """
    mmdd = filepath.stem  # e.g. "0101"
    title = data.get("title", "")
    leak_rows = []

    # --- Clue leaks ---
    clue_leak_count = 0
    for hw in data.get("hiddenWords", []):
        word = hw["word"]
        for clue_obj in hw.get("clues", []):
            clue_text = clue_obj.get("clue", "")
            leaked_word = _clue_word_leaks(nlp, word, clue_text)
            if leaked_word:
                clue_leak_count += 1
                leak_rows.append({
                    "mmdd": mmdd,
                    "title": title,
                    "leak_type": "clue_leak",
                    "hidden_word": word,
                    "clue_type": clue_obj.get("type", ""),
                    "clue_text": clue_text,
                    "leaked_word": leaked_word,
                    "penalty": -0.5,
                })

    # --- Title spoilers ---
    title_leak_count = 0
    title_words = set(title.lower().split())
    for hw in data.get("hiddenWords", []):
        word = hw["word"].lower()
        # Exact match (same as score_title_spoiler)
        if word in title_words:
            title_leak_count += 1
            leak_rows.append({
                "mmdd": mmdd,
                "title": title,
                "leak_type": "title_spoiler",
                "hidden_word": hw["word"],
                "clue_type": "",
                "clue_text": "",
                "leaked_word": word,
                "penalty": -0.5,
            })
            continue
        # Stemming-aware title check
        hw_lemma = _get_lemma(nlp, word)
        for tw in title_words:
            if len(tw) < 4:
                continue
            tw_lemma = _get_lemma(nlp, tw)
            if hw_lemma == tw_lemma:
                title_leak_count += 1
                leak_rows.append({
                    "mmdd": mmdd,
                    "title": title,
                    "leak_type": "title_spoiler_stem",
                    "hidden_word": hw["word"],
                    "clue_type": "",
                    "clue_text": "",
                    "leaked_word": tw,
                    "penalty": -0.5,
                })
                break

    total_penalty = -0.5 * (clue_leak_count + title_leak_count)

    # Classify fix category
    if clue_leak_count and title_leak_count:
        fix_category = "both"
    elif clue_leak_count:
        fix_category = "clue_leak"
    elif title_leak_count:
        fix_category = "title_spoiler"
    else:
        fix_category = "clean"

    summary_row = {
        "mmdd": mmdd,
        "title": title,
        "clue_leak_count": clue_leak_count,
        "title_leak_count": title_leak_count,
        "total_penalty": total_penalty,
        "fix_category": fix_category,
    }

    return leak_rows, summary_row


def load_puzzles(file_paths: List[str] = None) -> List[Tuple[Path, Dict]]:
    """Load puzzle JSON files."""
    results = []
    if file_paths:
        for fp in file_paths:
            path = Path(fp)
            if not path.is_absolute():
                path = Path.cwd() / path
            if path.exists():
                with open(path, encoding="utf-8") as f:
                    results.append((path, json.load(f)))
            else:
                print(f"Warning: File not found: {path}")
    else:
        for path in sorted(_MMDD_DIR.glob("*.json")):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                if "hiddenWords" in data and "text" in data:
                    results.append((path, data))
            except (json.JSONDecodeError, KeyError):
                pass
    return results


def main():
    parser = argparse.ArgumentParser(description="Audit ClueChain puzzles for leaks")
    parser.add_argument("--file", nargs="+", default=None,
                        help="Audit specific files (default: all puzzles)")
    args = parser.parse_args()

    nlp = _load_spacy_model()
    puzzles = load_puzzles(args.file)
    print(f"Loaded {len(puzzles)} puzzles")

    all_leak_rows = []
    all_summary_rows = []

    for filepath, data in puzzles:
        leak_rows, summary_row = audit_puzzle(nlp, filepath, data)
        all_leak_rows.extend(leak_rows)
        all_summary_rows.append(summary_row)

    # Sort summary by worst penalty first
    all_summary_rows.sort(key=lambda r: r["total_penalty"])

    # Write CSVs
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    audit_fields = ["mmdd", "title", "leak_type", "hidden_word", "clue_type",
                    "clue_text", "leaked_word", "penalty"]
    with open(_AUDIT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=audit_fields)
        writer.writeheader()
        writer.writerows(all_leak_rows)

    summary_fields = ["mmdd", "title", "clue_leak_count", "title_leak_count",
                      "total_penalty", "fix_category"]
    with open(_SUMMARY_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=summary_fields)
        writer.writeheader()
        writer.writerows(all_summary_rows)

    # Print stats
    puzzles_with_clue_leaks = sum(1 for r in all_summary_rows if r["clue_leak_count"] > 0)
    puzzles_with_title_leaks = sum(1 for r in all_summary_rows if r["title_leak_count"] > 0)
    puzzles_with_both = sum(1 for r in all_summary_rows if r["fix_category"] == "both")
    total_clue_leaks = sum(r["clue_leak_count"] for r in all_summary_rows)
    total_title_leaks = sum(r["title_leak_count"] for r in all_summary_rows)
    total_penalty = sum(r["total_penalty"] for r in all_summary_rows)

    print(f"\n--- Leak Audit Summary ---")
    print(f"Total puzzles:              {len(puzzles)}")
    print(f"Puzzles with clue leaks:    {puzzles_with_clue_leaks}")
    print(f"Puzzles with title spoilers: {puzzles_with_title_leaks}")
    print(f"Puzzles with both:          {puzzles_with_both}")
    print(f"Total clue leaks:           {total_clue_leaks}")
    print(f"Total title spoilers:       {total_title_leaks}")
    print(f"Total penalty sum:          {total_penalty}")
    print(f"\nOutput:")
    print(f"  {_AUDIT_CSV}")
    print(f"  {_SUMMARY_CSV}")


if __name__ == "__main__":
    main()
