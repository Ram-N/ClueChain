#!/usr/bin/env python3
"""
ClueChain Paragraph Quality Scorer

Scores paragraphs on multiple quality dimensions using a hybrid approach:
- Rule-based scores (spaCy POS tagging, variety metrics) — fast, no API calls
- LLM scores (Groq) for subjective dimensions — one call per paragraph

Usage:
    python scripts/score_paragraphs.py                     # Score all unscored (resumes)
    python scripts/score_paragraphs.py --batch-size 20     # Score only 20 unscored then stop
    python scripts/score_paragraphs.py --force              # Re-score everything
    python scripts/score_paragraphs.py --file <path>        # Score single file
    python scripts/score_paragraphs.py --dry-run            # Show what would be scored
    python scripts/score_paragraphs.py --delay 2.0          # Custom API delay

Requirements:
    - GROQ_API_KEY in .env file (for LLM scoring)
    - python -m spacy download en_core_web_sm
"""

import argparse
import csv
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from dotenv import load_dotenv
except ImportError:
    print("Error: Missing python-dotenv. Run: uv pip install python-dotenv")
    sys.exit(1)

try:
    from wordfreq import zipf_frequency
except ImportError:
    print("Error: Missing wordfreq. Run: uv pip install wordfreq")
    sys.exit(1)

try:
    import spacy
except ImportError:
    print("Error: Missing spacy. Run: uv pip install spacy")
    sys.exit(1)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

GROQ_MODEL = "openai/gpt-oss-120b"
_SCRIPT_DIR = Path(__file__).parent
_PROMPTS_DIR = _SCRIPT_DIR / "prompts"
_OUTPUT_DIR = _SCRIPT_DIR / "output"
_DATA_DIR = _SCRIPT_DIR.parent / "assets" / "data"
_MMDD_DIR = _DATA_DIR / "puzzles" / "daily" / "mmdd"
_SCORES_FILE = _OUTPUT_DIR / "paragraph_scores.json"
_RANKINGS_CSV = _OUTPUT_DIR / "paragraph_rankings.csv"
_RANKINGS_MD = _OUTPUT_DIR / "paragraph_rankings.md"

# Weights for final score calculation
WEIGHTS = {
    "word_quality": 0.20,       # reduced from 0.30 to make room for readability
    "variety": 0.15,
    "readability": 0.10,        # new: rule-based prose readability
    "connectivity": 0.20,
    "clueability": 0.15,
    "discovery_curve": 0.10,
    "narrative_interest": 0.10,
}

# POS scoring for word quality
POS_SCORES = {
    "NOUN": 2, "PROPN": 2,
    "VERB": 1,
    "ADJ": 1,
    "ADV": 0,
    "DET": -5, "ADP": -5, "CONJ": -5, "CCONJ": -5, "SCONJ": -5,
    "PRON": -5, "AUX": -5, "PART": -5,
}

# Concrete word categories for bonus scoring
CONCRETE_CATEGORIES = {
    "animals": {"dog", "cat", "bird", "fish", "horse", "bear", "wolf", "lion",
                "tiger", "eagle", "whale", "shark", "deer", "fox", "rabbit",
                "snake", "elephant", "monkey", "cow", "pig", "chicken", "duck",
                "goat", "sheep", "turtle", "frog", "owl", "hawk", "dolphin",
                "bat", "mouse", "rat", "ant", "bee", "butterfly", "spider"},
    "tools": {"hammer", "saw", "drill", "wrench", "knife", "scissors", "needle",
              "axe", "shovel", "rake", "brush", "pen", "pencil", "compass",
              "ruler", "pliers", "screwdriver", "chisel"},
    "buildings": {"house", "castle", "temple", "church", "tower", "bridge",
                  "barn", "cabin", "palace", "fortress", "cottage", "mansion",
                  "shed", "warehouse", "factory", "stadium", "theater", "museum",
                  "library", "school", "hospital", "prison", "lighthouse"},
    "food": {"bread", "rice", "meat", "fish", "fruit", "apple", "orange",
             "banana", "grape", "cheese", "butter", "milk", "egg", "salt",
             "sugar", "pepper", "cake", "pie", "soup", "stew", "corn",
             "wheat", "potato", "tomato", "onion", "garlic", "honey"},
    "body": {"hand", "foot", "head", "eye", "ear", "nose", "mouth", "arm",
             "leg", "finger", "heart", "bone", "brain", "blood", "skin",
             "hair", "teeth", "tongue", "shoulder", "knee", "chest", "spine"},
    "weather": {"rain", "snow", "storm", "wind", "thunder", "lightning",
                "cloud", "fog", "frost", "hail", "drought", "flood",
                "hurricane", "tornado", "blizzard", "sunshine"},
    "vehicles": {"car", "truck", "bus", "train", "ship", "boat", "plane",
                 "bicycle", "motorcycle", "wagon", "cart", "sled", "canoe",
                 "rocket", "helicopter", "submarine"},
    "instruments": {"guitar", "piano", "drum", "violin", "flute", "trumpet",
                    "harp", "bell", "horn", "whistle", "organ", "banjo"},
}
ALL_CONCRETE_WORDS = set()
for cat_words in CONCRETE_CATEGORIES.values():
    ALL_CONCRETE_WORDS.update(cat_words)


# ---------------------------------------------------------------------------
# LLM provider helpers — multi-key rotation with automatic fallback
# ---------------------------------------------------------------------------

NIM_BASE_URL = "https://integrate.api.nvidia.com/v1"
NIM_MODEL = "deepseek-ai/deepseek-v4-pro-0813"


class LLMProvider:
    """Wraps one or more API backends with automatic key rotation and fallback."""

    def __init__(self):
        self._backends: List[Tuple[str, object, str]] = []  # (name, client, model)
        self._current = 0

    def add_groq(self, api_key: str):
        try:
            from groq import Groq
            self._backends.append(("groq", Groq(api_key=api_key), GROQ_MODEL))
        except ImportError:
            raise ImportError("groq package not installed. Run: uv pip install groq")

    def add_nim(self, api_key: str):
        try:
            from openai import OpenAI
            client = OpenAI(base_url=NIM_BASE_URL, api_key=api_key)
            self._backends.append(("nim", client, NIM_MODEL))
        except ImportError:
            raise ImportError("openai package not installed. Run: uv pip install openai")

    @property
    def name(self) -> str:
        if not self._backends:
            return "none"
        return self._backends[self._current][0]

    def _rotate(self) -> bool:
        """Move to next backend. Returns False if exhausted."""
        next_idx = self._current + 1
        if next_idx >= len(self._backends):
            return False
        self._current = next_idx
        name = self._backends[self._current][0]
        print(f"    >> Rotated to {name} (backend {self._current + 1}/{len(self._backends)})")
        return True

    def call(self, system_prompt: str, user_prompt: str) -> str:
        """Call the current backend, rotating on rate-limit errors."""
        while True:
            name, client, model = self._backends[self._current]
            try:
                kwargs = dict(
                    model=model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=0,  # deterministic: scores are compared across runs
                    max_tokens=2000,
                )
                # NIM doesn't support response_format json_object
                if name != "nim":
                    kwargs["response_format"] = {"type": "json_object"}
                response = client.chat.completions.create(**kwargs)
                content = response.choices[0].message.content
                if not content:
                    raise ValueError(f"{name} returned empty response")
                return content
            except Exception as e:
                err_str = str(e)
                is_rate_limit = "429" in err_str or "rate" in err_str.lower()
                if is_rate_limit and self._rotate():
                    continue
                raise


def _build_provider(force: Optional[str] = None) -> Optional[LLMProvider]:
    """Build an LLMProvider from environment variables."""
    provider = LLMProvider()

    groq_keys = [k for k in [
        os.getenv("GROQ_API_KEY"),
        os.getenv("GROQ_API_KEY2"),
        os.getenv("GROQ_API_KEY3"),
    ] if k]

    nim_key = os.getenv("NIM_API_KEY")

    if force == "nim":
        if not nim_key:
            print("Error: --nim specified but NIM_API_KEY not set.")
            sys.exit(1)
        provider.add_nim(nim_key)
        for k in groq_keys:
            provider.add_groq(k)
    else:
        # Default: Groq first (all keys), then NIM as fallback
        for k in groq_keys:
            provider.add_groq(k)
        if nim_key:
            provider.add_nim(nim_key)

    if not provider._backends:
        return None

    names = [b[0] for b in provider._backends]
    print(f"LLM backends: {', '.join(names)} ({len(names)} total)")
    return provider


# ---------------------------------------------------------------------------
# Rule-based scoring
# ---------------------------------------------------------------------------

def _load_spacy_model():
    """Load spaCy English model."""
    try:
        return spacy.load("en_core_web_sm")
    except OSError:
        print("Error: spaCy model not found. Run: python -m spacy download en_core_web_sm")
        sys.exit(1)


def score_word_quality(nlp, paragraph_data: Dict) -> Tuple[float, str]:
    """
    Score hidden words based on POS tags, word length, and concreteness.
    Returns (score 0-10, reason string).
    """
    text = paragraph_data["text"]
    hidden_words = [hw["word"].lower() for hw in paragraph_data["hiddenWords"]]

    doc = nlp(text)

    # Map hidden words to their in-context POS tags
    word_pos = {}
    for token in doc:
        if token.text.lower() in hidden_words and token.text.lower() not in word_pos:
            word_pos[token.text.lower()] = token.pos_

    total_raw = 0
    details = []

    for word in hidden_words:
        raw = 0

        # POS score
        pos = word_pos.get(word, "NOUN")  # default to NOUN if not found
        pos_val = POS_SCORES.get(pos, 0)
        raw += pos_val

        # Word length penalty
        if len(word) < 4:
            raw -= 1

        # Concreteness bonus
        if word in ALL_CONCRETE_WORDS:
            raw += 1

        total_raw += raw
        details.append(f"{word}({pos}:{raw:+d})")

    # Normalize: raw range is roughly -6 to +3 per word, so -60 to +30 total
    # Map to 0-10 scale
    # Midpoint around 10 (average +1 per word) -> score 5
    normalized = max(0, min(10, (total_raw + 20) / 4.0))

    # Count function words (POS score < 0)
    func_count = sum(1 for w in hidden_words if POS_SCORES.get(word_pos.get(w, "NOUN"), 0) < 0)
    noun_count = sum(1 for w in hidden_words if word_pos.get(w, "NOUN") in ("NOUN", "PROPN"))

    reason = f"{noun_count} nouns, {func_count} function words"
    return round(normalized, 1), reason


def score_variety(nlp, paragraph_data: Dict) -> Tuple[float, str]:
    """
    Score variety based on POS diversity, word length spread, and related_words groupings.
    Returns (score 0-10, reason string).
    """
    text = paragraph_data["text"]
    hidden_words_data = paragraph_data["hiddenWords"]
    hidden_words = [hw["word"].lower() for hw in hidden_words_data]

    doc = nlp(text)

    # POS diversity: count unique POS tags among hidden words
    word_pos = {}
    for token in doc:
        if token.text.lower() in hidden_words and token.text.lower() not in word_pos:
            word_pos[token.text.lower()] = token.pos_

    pos_tags = [word_pos.get(w, "NOUN") for w in hidden_words]
    unique_pos = len(set(pos_tags))
    # 1 unique = 0, 5+ unique = 10
    pos_diversity = min(10, (unique_pos - 1) * 2.5)

    # Word length spread
    lengths = [len(w) for w in hidden_words]
    if len(lengths) > 1:
        length_std = statistics.stdev(lengths)
        # std of 0 = 0, std of 3+ = 10
        length_diversity = min(10, length_std * 3.33)
    else:
        length_diversity = 0

    # Related words groupings: count independent groups
    # Words with no related_words are independent; words sharing related_words form groups
    groups = []
    assigned = set()
    for hw in hidden_words_data:
        word = hw["word"].lower()
        if word in assigned:
            continue
        related = [r.lower() for r in hw.get("related_words", [])]
        if related:
            group = {word} | set(related)
            assigned.update(group)
            groups.append(group)
        else:
            assigned.add(word)
            groups.append({word})

    # More independent groups = higher variety
    # 10 independent = 10, 1 big group = 2
    group_diversity = min(10, groups.__len__() * 1.25) if groups else 5

    # Combine: 40% POS, 30% length, 30% groups
    score = pos_diversity * 0.4 + length_diversity * 0.3 + group_diversity * 0.3

    reason = f"{unique_pos} POS types, {len(groups)} word groups, length std={round(statistics.stdev(lengths), 1) if len(lengths) > 1 else 0}"
    return round(max(0, min(10, score)), 1), reason


def score_title_spoiler(paragraph_data: Dict) -> Tuple[float, str]:
    """
    Penalize puzzles where hidden words appear in the title.
    A word in the title is a dead giveaway — players see the title before guessing.
    Returns (penalty <= 0, reason string).
    """
    title = paragraph_data.get("title", "")
    title_words = set(title.lower().split())
    hidden_words = [hw["word"].lower() for hw in paragraph_data["hiddenWords"]]

    spoiled = [w for w in hidden_words if w in title_words]

    if not spoiled:
        return 0.0, "no spoilers"

    # -0.5 per spoiled word (on the 0-10 scale, so -5 per word on the 0-100 scale)
    penalty = -0.5 * len(spoiled)
    reason = f"{len(spoiled)} hidden word(s) in title: {', '.join(spoiled)}"
    return round(penalty, 1), reason


def _get_lemma(nlp, word: str) -> str:
    """Get the lemma of a word using spaCy."""
    doc = nlp(word.lower())
    return doc[0].lemma_ if doc else word.lower()


def _shared_prefix_len(a: str, b: str) -> int:
    """Return the length of the shared prefix between two strings."""
    i = 0
    for ca, cb in zip(a, b):
        if ca != cb:
            break
        i += 1
    return i


# Common prefixes that don't indicate a shared root
# e.g. "intermittent" and "intervals" both start with "inter" but are unrelated
_FALSE_PREFIX_ROOTS = {
    "inter", "multi", "super", "trans", "under", "over", "extra", "ultra",
    "micro", "macro", "counter", "semi", "anti", "auto", "pre", "post",
    "mis", "non", "sub", "fore", "out", "re", "un",
}


def _clue_word_leaks(nlp, hidden_word: str, clue_text: str) -> Optional[str]:
    """
    Check if a hidden word or its variant leaks into a clue using spaCy lemmatization
    and shared-prefix heuristics.
    Returns the leaking clue word if found, or None.
    """
    hw_lower = hidden_word.lower()
    hw_lemma = _get_lemma(nlp, hw_lower)

    clue_doc = nlp(clue_text.lower())

    for token in clue_doc:
        if not token.is_alpha or len(token.text) < 3:
            continue

        cw = token.text.lower()
        cw_lemma = token.lemma_

        # Check 1: exact word match (case-insensitive)
        if hw_lower == cw:
            return cw

        # Check 2: lemmas match (e.g. "coastal" / "coast" -> "coast")
        if hw_lemma == cw_lemma:
            return cw

        # Check 3: one lemma starts with the other
        # Catches: reader(lemma:reader) vs reads(lemma:read) — "reader".startswith("read")
        # Requires the shorter lemma to be >= 60% of the longer to avoid
        # false positives like participation/part
        if len(hw_lemma) >= 4 and len(cw_lemma) >= 4:
            shorter_lemma = hw_lemma if len(hw_lemma) <= len(cw_lemma) else cw_lemma
            longer_lemma = cw_lemma if len(hw_lemma) <= len(cw_lemma) else hw_lemma
            if len(shorter_lemma) / len(longer_lemma) >= 0.6:
                if longer_lemma.startswith(shorter_lemma):
                    # Skip if the shorter lemma is a common prefix word
                    if shorter_lemma not in _FALSE_PREFIX_ROOTS:
                        return cw

        # Check 4: shared prefix of 5+ chars between the raw words
        # Catches: narrator vs narrates (share "narrat", 6 chars)
        #          nature vs natural (share "natur", 5 chars)
        # Avoids: intermittent vs intervals (share "inter" — a common prefix)
        if len(hw_lower) >= 5 and len(cw) >= 5:
            plen = _shared_prefix_len(hw_lower, cw)
            if plen >= 5:
                shared = hw_lower[:plen]
                # Skip if the shared part is just a common Latin/Greek prefix
                if shared not in _FALSE_PREFIX_ROOTS:
                    return cw

    return None


def score_length_penalty(paragraph_data: Dict) -> Tuple[float, str]:
    """
    Penalize paragraphs that are too short or too long for 10 hidden words.
    Ideal range: 90-160 words. Graduated penalties outside that range.
    Returns (penalty <= 0, reason string).
    """
    text = paragraph_data.get("text", "")
    word_count = len(text.split())

    if word_count < 50:
        penalty = -1.5
        reason = f"{word_count} words — far too short for 10 hidden words"
    elif word_count < 75:
        penalty = -1.0
        reason = f"{word_count} words — too short, words will be cramped"
    elif word_count < 90:
        penalty = -0.5
        reason = f"{word_count} words — slightly short"
    elif word_count <= 160:
        penalty = 0.0
        reason = f"{word_count} words — ideal range"
    elif word_count <= 175:
        penalty = 0.0
        reason = f"{word_count} words — acceptable"
    elif word_count <= 200:
        penalty = -0.5
        reason = f"{word_count} words — slightly long"
    else:
        penalty = -5.0
        reason = f"{word_count} words — REJECTED, exceeds 200-word limit"

    return penalty, reason


def score_readability(paragraph_data: Dict) -> Tuple[float, str]:
    """
    Score prose readability for a casual word-game player.
    Uses average word length, average sentence length, and proportion of
    very long words (10+ chars) as proxies — no syllable counting needed.

    LaTeX tokens like "displaystyle" inflate average word length, which
    naturally tanks the score for math-heavy paragraphs.

    Returns (score 0-10, reason string).
    """
    text = paragraph_data.get("text", "")

    # Alphabetic tokens only — ignores numbers, symbols, LaTeX punctuation
    words = re.findall(r'[a-zA-Z]+', text)
    if not words:
        return 0.0, "no readable text"

    sentences = [s.strip() for s in re.split(r'[.!?]+', text) if s.strip()]

    avg_word_len = sum(len(w) for w in words) / len(words)
    avg_sent_len = len(words) / max(len(sentences), 1)
    long_word_ratio = sum(1 for w in words if len(w) >= 10) / len(words)

    # Word length component (max 4 pts): ideal ≤4.5 chars, -1pt per 0.5 chars over
    word_score = max(0.0, 4.0 - max(0.0, (avg_word_len - 4.5) * 1.2))

    # Sentence length component (max 3 pts): ideal ≤15 words, -1pt per 5 words over
    sent_score = max(0.0, 3.0 - max(0.0, (avg_sent_len - 15) / 5))

    # Long-word ratio component (max 3 pts): ideal ≤5%, -1pt per 10pp over
    ratio_score = max(0.0, 3.0 - max(0.0, (long_word_ratio - 0.05) / 0.10))

    total = word_score + sent_score + ratio_score
    score = round(min(10.0, max(0.0, total)), 1)

    reason = (
        f"avg word {avg_word_len:.1f} chars, "
        f"avg sentence {avg_sent_len:.1f} words, "
        f"{long_word_ratio:.0%} long words (≥10 chars)"
    )
    return score, reason


def score_technical_notation_penalty(paragraph_data: Dict) -> Tuple[float, str]:
    """
    Penalize paragraphs that contain mathematical notation, LaTeX markup,
    or heavy technical symbols — content that is unreadable for a casual player.

    Returns (penalty <= 0, reason string).
    """
    text = paragraph_data.get("text", "")
    indicators = []

    # LaTeX displaystyle blocks — the strongest single signal
    latex_display = len(re.findall(r'\{displaystyle', text))
    if latex_display:
        indicators.append(f"{latex_display} LaTeX displaystyle block(s)")

    # LaTeX backslash commands: \frac, \sum, \alpha, \ldots, etc.
    latex_cmds = re.findall(r'\\[a-zA-Z]{2,}', text)
    if latex_cmds:
        unique_cmds = sorted(set(latex_cmds))[:4]
        indicators.append(f"LaTeX commands ({', '.join(unique_cmds)})")

    # Subscript/superscript blocks: _{...} or ^{...}
    if re.search(r'[_^]\{', text):
        indicators.append("subscript/superscript blocks")

    # Indexed variable sequences, e.g. "W 1 , W 2" or "S_1, S_2"
    if re.search(r'\b[A-Z]\s*[0-9]\s*,\s*[A-Z]\s*[0-9]', text):
        indicators.append("indexed variable sequences")

    # Unicode mathematical symbols
    math_syms = re.findall(r'[∑∫∏√∞≤≥≠≈∈∉⊂⊃∪∩∀∃∂∇±×÷→←↑↓⟨⟩…]', text)
    if math_syms:
        indicators.append(f"math Unicode symbols ({len(math_syms)})")

    if not indicators:
        return 0.0, "no technical notation"

    # Penalty scales with severity; latex_display count is the primary driver
    if latex_display >= 3 or len(indicators) >= 3:
        penalty = -2.0
    elif latex_display >= 1 or len(indicators) >= 2:
        penalty = -1.5
    else:
        penalty = -1.0

    reason = "Technical notation: " + "; ".join(indicators)
    return round(penalty, 1), reason


# Entity types that make a hidden word part of a name (Wild Bird *Fund*,
# Nobel *Prize*) or a proper noun itself (Mexico, Ramadan, English)
_NAME_ENT_TYPES = {"PERSON", "ORG", "GPE", "LOC", "FAC", "EVENT", "WORK_OF_ART",
                   "LAW", "PRODUCT", "NORP", "LANGUAGE"}


def score_proper_noun_penalty(nlp, paragraph_data: Dict) -> Tuple[float, str]:
    """
    Penalize hidden words that are proper nouns or fragments of names. A word
    counts only if every occurrence is capitalized mid-sentence (not all-caps)
    AND spaCy tags it as a proper noun or named entity; capitalization alone
    over-flags, and spaCy alone flags ordinary words like "ragas".
    -0.5 per word, capped at -1.5.
    """
    text = re.sub(r'^\s*(\d+\.\s*)?Title:.*\n', '', paragraph_data.get("text", ""))
    doc = nlp(text)
    named = []
    for hw in paragraph_data.get("hiddenWords", []):
        word = hw["word"].lower()
        toks = [t for t in doc if t.text.lower() == word]
        if toks and all(
            t.text[0].isupper() and not t.text.isupper() and not t.is_sent_start
            and (t.pos_ == "PROPN" or t.ent_type_ in _NAME_ENT_TYPES)
            for t in toks
        ):
            named.append(hw["word"])
    if not named:
        return 0.0, "no proper nouns"
    return max(-1.5, -0.5 * len(named)), f"proper noun or part of a name: {', '.join(named)}"


def score_rare_word_penalty(paragraph_data: Dict) -> Tuple[float, str]:
    """
    Penalize puzzles that lean on rare words. One rare word is fine (that's a
    Hard word); each one after the first costs -0.5, capped at -1.5. Rare means
    a wordfreq Zipf frequency below 2.0 (hantavirus 1.8, ragas 1.9; common
    words are 4-6). Familiarity can't tell a fun hard word from jargon, so this
    only catches puzzles stacked with them (vitreoretinal + pterygium + ...).
    """
    rare = [hw["word"] for hw in paragraph_data.get("hiddenWords", [])
            if zipf_frequency(hw["word"].lower(), "en") < 2.0]
    if len(rare) <= 1:
        return 0.0, f"{len(rare)} rare word(s)" + (f": {rare[0]}" if rare else "")
    return max(-1.5, -0.5 * (len(rare) - 1)), f"{len(rare)} rare words: {', '.join(rare)}"


def score_clue_leaks(nlp, paragraph_data: Dict) -> Tuple[float, str]:
    """
    Penalize puzzles where a hidden word (or variant) appears in its own clues.
    Uses spaCy lemmatization to catch morphological variants (e.g. narrator/narrates).
    This is a major quality issue — seeing a form of the answer in the clue
    either gives it away or misleads the solver.
    Returns (penalty <= 0, reason string).
    """
    leaks = []

    for hw in paragraph_data["hiddenWords"]:
        word = hw["word"]
        for clue_obj in hw.get("clues", []):
            clue_text = clue_obj.get("clue", "")
            leaked_word = _clue_word_leaks(nlp, word, clue_text)
            if leaked_word:
                leak_desc = f'"{word}" -> {clue_obj["type"]} clue has "{leaked_word}"'
                leaks.append(leak_desc)

    if not leaks:
        return 0.0, "no clue leaks"

    # -0.5 per leaked clue (harsh — this is a serious quality issue)
    penalty = -0.5 * len(leaks)
    reason = f"{len(leaks)} clue leak(s): " + "; ".join(leaks)
    return round(penalty, 1), reason


# ---------------------------------------------------------------------------
# LLM scoring
# ---------------------------------------------------------------------------

def format_hidden_words_section(hidden_words: List[Dict]) -> str:
    """Format hidden words and clues for the LLM prompt."""
    lines = []
    for i, hw in enumerate(hidden_words, 1):
        lines.append(f"### Word {i}: **{hw['word']}** (Difficulty: {hw['difficulty']})")
        related = hw.get("related_words", [])
        if related:
            lines.append(f"Related to: {', '.join(related)}")
        for clue in hw.get("clues", []):
            lines.append(f"- [{clue['type']}, {clue['points']}pts] {clue['clue']}")
        lines.append("")
    return "\n".join(lines)


def score_with_llm(provider: LLMProvider, paragraph_data: Dict) -> Optional[Dict]:
    """
    Get LLM scores for subjective dimensions.
    Returns dict with connectivity, clueability, discovery_curve, narrative_interest, catalog_penalty.
    Returns None on failure.
    """
    system_prompt = (_PROMPTS_DIR / "scoring_system_prompt.txt").read_text(encoding="utf-8")
    template = (_PROMPTS_DIR / "scoring_user_prompt_template.txt").read_text(encoding="utf-8")

    hidden_section = format_hidden_words_section(paragraph_data["hiddenWords"])

    user_prompt = (template
        .replace("{title}", paragraph_data.get("title", "Untitled"))
        .replace("{date}", paragraph_data.get("date", "unknown"))
        .replace("{text}", paragraph_data["text"])
        .replace("{hidden_words_section}", hidden_section)
    )

    raw = provider.call(system_prompt, user_prompt)
    result = json.loads(raw)

    # Validate expected keys
    expected = ["connectivity", "clueability", "discovery_curve", "narrative_interest", "catalog_penalty"]
    for key in expected:
        if key not in result:
            raise ValueError(f"LLM response missing key: {key}")
        if "score" not in result[key]:
            raise ValueError(f"LLM response missing 'score' in {key}")

    return result


# ---------------------------------------------------------------------------
# Score computation and aggregation
# ---------------------------------------------------------------------------

def compute_final_score(scores: Dict) -> float:
    """Compute weighted final score from individual dimension scores."""
    total = 0.0
    for dim, weight in WEIGHTS.items():
        if dim in scores and scores[dim] is not None:
            total += scores[dim] * weight

    # Add raw penalties (deductions)
    for penalty_key in ("catalog_penalty", "title_spoiler", "clue_leaks",
                        "length_penalty", "technical_notation_penalty",
                        "proper_noun_penalty", "rare_word_penalty"):
        val = scores.get(penalty_key, 0)
        if val is not None:
            total += val

    return round(total, 2)


def compute_partial_score(scores: Dict) -> Tuple[float, float]:
    """
    Compute score using only available dimensions.
    Returns (score, weight_covered) where weight_covered is the fraction of total weight used.
    """
    total = 0.0
    weight_used = 0.0

    for dim, weight in WEIGHTS.items():
        if dim in scores and scores[dim] is not None:
            total += scores[dim] * weight
            weight_used += weight

    penalties = 0.0
    for penalty_key in ("catalog_penalty", "title_spoiler", "clue_leaks",
                        "length_penalty", "technical_notation_penalty",
                        "proper_noun_penalty", "rare_word_penalty"):
        val = scores.get(penalty_key, 0) or 0
        penalties += val

    if weight_used > 0:
        # Scale up to what a full score would be (proportional estimate)
        estimated_full = (total / weight_used) + penalties
        return round(estimated_full, 2), round(weight_used, 2)

    return 0.0, 0.0


def classify_tier(score: float) -> str:
    """Classify a score into a tier."""
    if score >= 7.5:
        return "Top"
    elif score >= 5.0:
        return "Middle"
    else:
        return "Bottom"


def classify_overall_rating(total_score: float) -> str:
    """Classify a 0-100 total score into an overall rating."""
    if total_score >= 75:
        return "good"
    elif total_score >= 50:
        return "okay"
    else:
        return "poor"


def compute_total_score(scores: Dict, has_llm: bool) -> float:
    """Compute a 0-100 total score from dimension scores."""
    if has_llm:
        final = compute_final_score(scores)
    else:
        final, _ = compute_partial_score(scores)
    return round(max(0, min(100, final * 10)), 1)


# ---------------------------------------------------------------------------
# File I/O
# ---------------------------------------------------------------------------

def stamp_summary_fields(all_scores: Dict):
    """Add total_score and overall_rating to every entry."""
    for filename, entry in all_scores.items():
        scores = entry.get("scores", {})
        has_llm = entry.get("has_llm_scores", False)
        total = compute_total_score(scores, has_llm)
        entry["total_score"] = total
        entry["overall_rating"] = classify_overall_rating(total)


def load_paragraph_files(data_dir: Path, files: Optional[List[str]] = None) -> List[Tuple[str, Dict]]:
    """Load paragraph JSON files. Returns list of (filename, data) tuples."""
    results = []
    if files:
        for file_path in files:
            path = Path(file_path)
            if not path.is_absolute():
                path = Path.cwd() / path
            if path.exists():
                with open(path, encoding="utf-8") as f:
                    results.append((path.name, json.load(f)))
            else:
                print(f"Error: File not found: {path}")
                sys.exit(1)
    else:
        # Scan the canonical mmdd directory
        mmdd_dir = data_dir / "puzzles" / "daily" / "mmdd"
        for path in sorted(mmdd_dir.glob("*.json")):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                if "hiddenWords" in data and "text" in data:
                    results.append((path.name, data))
            except (json.JSONDecodeError, KeyError):
                pass
    return results


def load_scores(scores_file: Path) -> Dict:
    """Load existing scores from checkpoint file."""
    if scores_file.exists():
        with open(scores_file, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_scores(scores: Dict, scores_file: Path):
    """Save scores to checkpoint file."""
    scores_file.parent.mkdir(parents=True, exist_ok=True)
    with open(scores_file, "w", encoding="utf-8") as f:
        json.dump(scores, f, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------

def generate_rankings(all_scores: Dict) -> List[Dict]:
    """Generate ranked list from scores. Returns list of row dicts sorted by score desc."""
    rows = []
    for filename, entry in all_scores.items():
        scores = entry.get("scores", {})
        has_llm = entry.get("has_llm_scores", False)

        if has_llm:
            final = compute_final_score(scores)
            score_type = "full"
        else:
            final, weight_covered = compute_partial_score(scores)
            score_type = f"partial ({int(weight_covered * 100)}%)"

        total = round(max(0, min(100, final * 10)), 1)

        rows.append({
            "filename": filename,
            "title": entry.get("title", ""),
            "final_score": final,
            "total_score": total,
            "overall_rating": classify_overall_rating(total),
            "score_type": score_type,
            "tier": classify_tier(final),
            "word_quality": scores.get("word_quality"),
            "variety": scores.get("variety"),
            "readability": scores.get("readability"),
            "connectivity": scores.get("connectivity"),
            "clueability": scores.get("clueability"),
            "discovery_curve": scores.get("discovery_curve"),
            "narrative_interest": scores.get("narrative_interest"),
            "catalog_penalty": scores.get("catalog_penalty"),
            "title_spoiler": scores.get("title_spoiler"),
            "clue_leaks": scores.get("clue_leaks"),
            "length_penalty": scores.get("length_penalty"),
            "technical_notation_penalty": scores.get("technical_notation_penalty"),
            "proper_noun_penalty": scores.get("proper_noun_penalty"),
            "rare_word_penalty": scores.get("rare_word_penalty"),
        })

    rows.sort(key=lambda r: r["final_score"], reverse=True)
    return rows


def write_rankings_csv(rows: List[Dict], output_path: Path):
    """Write rankings to CSV."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["rank", "filename", "title", "total_score", "overall_rating",
                  "final_score", "tier", "score_type",
                  "word_quality", "variety", "readability",
                  "connectivity", "clueability",
                  "discovery_curve", "narrative_interest", "catalog_penalty",
                  "title_spoiler", "clue_leaks", "length_penalty",
                  "technical_notation_penalty", "proper_noun_penalty", "rare_word_penalty"]
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for i, row in enumerate(rows, 1):
            row_copy = dict(row)
            row_copy["rank"] = i
            writer.writerow(row_copy)


def write_rankings_md(rows: List[Dict], output_path: Path):
    """Write human-readable tier report."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    top = [r for r in rows if r["tier"] == "Top"]
    middle = [r for r in rows if r["tier"] == "Middle"]
    bottom = [r for r in rows if r["tier"] == "Bottom"]

    full_count = sum(1 for r in rows if r["score_type"] == "full")
    partial_count = len(rows) - full_count

    good = sum(1 for r in rows if r["overall_rating"] == "good")
    okay = sum(1 for r in rows if r["overall_rating"] == "okay")
    poor = sum(1 for r in rows if r["overall_rating"] == "poor")

    lines = [
        "# ClueChain Paragraph Quality Rankings",
        "",
        f"Generated: {time.strftime('%Y-%m-%d %H:%M')}",
        f"Total paragraphs: {len(rows)}",
        f"Fully scored (rule + LLM): {full_count}",
        f"Partially scored (rule only): {partial_count}",
        "",
        "## Summary",
        "",
        f"| Rating | Count | Score Range (0-100) |",
        f"|--------|-------|---------------------|",
        f"| Good | {good} | >= 75 |",
        f"| Okay | {okay} | 50 - 74 |",
        f"| Poor | {poor} | < 50 |",
        "",
    ]

    def _format_tier(tier_name: str, tier_rows: List[Dict]) -> List[str]:
        section = [f"## {tier_name} Tier ({len(tier_rows)} paragraphs)", ""]
        if not tier_rows:
            section.append("_No paragraphs in this tier._")
            section.append("")
            return section

        section.append("| # | Total | Rating | Type | Title | File |")
        section.append("|---|-------|--------|------|-------|------|")
        for i, r in enumerate(tier_rows, 1):
            total_str = f"{r['total_score']:.0f}"
            section.append(f"| {i} | {total_str}/100 | {r['overall_rating']} | {r['score_type']} | {r['title'][:40]} | {r['filename']} |")
        section.append("")
        return section

    lines.extend(_format_tier("Top", top))
    lines.extend(_format_tier("Middle", middle))
    lines.extend(_format_tier("Bottom", bottom))

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Score ClueChain paragraphs on quality dimensions",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python scripts/score_paragraphs.py                        # Rule-based + LLM-score 20 unscored (resumes)
  python scripts/score_paragraphs.py --batch-size 50        # LLM-score 50 unscored then stop
  python scripts/score_paragraphs.py --batch-size 0         # Rule-based only, no LLM
  python scripts/score_paragraphs.py --force                # Re-score everything from scratch
  python scripts/score_paragraphs.py --force --batch-size 0 # Fresh rule-based only
  python scripts/score_paragraphs.py --file a.json b.json   # Score specific files
  python scripts/score_paragraphs.py --dry-run              # Show what would be scored
  python scripts/score_paragraphs.py --delay 2.0            # Custom API delay
  python scripts/score_paragraphs.py --nim                  # Use NIM instead of Groq
  python scripts/score_paragraphs.py --no-rules             # LLM scoring only, skip spaCy
        """
    )
    parser.add_argument("--batch-size", type=int, default=20,
                        help="Max paragraphs to LLM-score per run (default: 20)")
    parser.add_argument("--force", action="store_true",
                        help="Re-score all paragraphs (ignore checkpoint)")
    parser.add_argument("--file", type=str, nargs="+", default=None,
                        help="Score one or more specific files")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show what would be scored without scoring")
    parser.add_argument("--delay", type=float, default=2.0,
                        help="Delay between API calls in seconds (default: 2.0)")
    parser.add_argument("--no-rules", action="store_true",
                        help="Skip rule-based scoring (spaCy POS/variety). Useful for LLM-only re-runs.")
    parser.add_argument("--nim", action="store_true",
                        help="Use NIM instead of Groq for LLM scoring")
    args = parser.parse_args()

    # Load env and spaCy (always needed for clue leak detection)
    load_dotenv()
    args.rules = not args.no_rules
    nlp = _load_spacy_model()

    # Load existing scores (checkpoint)
    # When --force is combined with --file, only clear those specific files
    # rather than wiping the entire store.
    all_scores = load_scores(_SCORES_FILE)
    if args.force:
        if args.file:
            for file_path in args.file:
                key = Path(file_path).name
                all_scores.pop(key, None)
        else:
            all_scores = {}

    # Load paragraph files
    paragraphs = load_paragraph_files(_DATA_DIR, args.file)
    print(f"Found {len(paragraphs)} paragraph files")

    if not paragraphs:
        print("No paragraph files found.")
        return

    # Phase 1: Rule-based scoring (only when --rules is passed)
    if args.rules:
        print("\n--- Phase 1: Rule-based scoring ---")
        rule_scored = 0
        for filename, data in paragraphs:
            wq_score, wq_reason = score_word_quality(nlp, data)
            var_score, var_reason = score_variety(nlp, data)

            if filename not in all_scores:
                all_scores[filename] = {
                    "title": data.get("title", ""),
                    "date": data.get("date", ""),
                    "scores": {},
                    "reasons": {},
                    "has_llm_scores": False,
                }

            all_scores[filename]["scores"]["word_quality"] = wq_score
            all_scores[filename]["scores"]["variety"] = var_score
            all_scores[filename]["reasons"]["word_quality"] = wq_reason
            all_scores[filename]["reasons"]["variety"] = var_reason
            rule_scored += 1

        print(f"Rule-based scores computed for {rule_scored} paragraphs")

        # Readability scoring (rule-based, no spaCy needed)
        for filename, data in paragraphs:
            rd_score, rd_reason = score_readability(data)
            all_scores[filename]["scores"]["readability"] = rd_score
            all_scores[filename]["reasons"]["readability"] = rd_reason

        # Save after rule-based phase
        stamp_summary_fields(all_scores)
        save_scores(all_scores, _SCORES_FILE)
    else:
        # Ensure entries exist for paragraphs not yet in all_scores
        for filename, data in paragraphs:
            if filename not in all_scores:
                all_scores[filename] = {
                    "title": data.get("title", ""),
                    "date": data.get("date", ""),
                    "scores": {},
                    "reasons": {},
                    "has_llm_scores": False,
                }

    # Title spoiler penalty (always runs — no spaCy or LLM needed)
    spoiler_count = 0
    for filename, data in paragraphs:
        ts_score, ts_reason = score_title_spoiler(data)
        if filename not in all_scores:
            all_scores[filename] = {
                "title": data.get("title", ""),
                "date": data.get("date", ""),
                "scores": {},
                "reasons": {},
                "has_llm_scores": False,
            }
        all_scores[filename]["scores"]["title_spoiler"] = ts_score
        all_scores[filename]["reasons"]["title_spoiler"] = ts_reason
        if ts_score < 0:
            spoiler_count += 1
    if spoiler_count:
        print(f"Title spoiler penalty applied to {spoiler_count} paragraphs")

    # Clue leak penalty (always runs — no spaCy or LLM needed)
    leak_count = 0
    for filename, data in paragraphs:
        cl_score, cl_reason = score_clue_leaks(nlp, data)
        if filename not in all_scores:
            all_scores[filename] = {
                "title": data.get("title", ""),
                "date": data.get("date", ""),
                "scores": {},
                "reasons": {},
                "has_llm_scores": False,
            }
        all_scores[filename]["scores"]["clue_leaks"] = cl_score
        all_scores[filename]["reasons"]["clue_leaks"] = cl_reason
        if cl_score < 0:
            leak_count += 1
    if leak_count:
        print(f"Clue leak penalty applied to {leak_count} paragraphs")

    # Length penalty (always runs — no spaCy or LLM needed)
    length_penalty_count = 0
    for filename, data in paragraphs:
        lp_score, lp_reason = score_length_penalty(data)
        if filename not in all_scores:
            all_scores[filename] = {
                "title": data.get("title", ""),
                "date": data.get("date", ""),
                "scores": {},
                "reasons": {},
                "has_llm_scores": False,
            }
        all_scores[filename]["scores"]["length_penalty"] = lp_score
        all_scores[filename]["reasons"]["length_penalty"] = lp_reason
        if lp_score < 0:
            length_penalty_count += 1
    if length_penalty_count:
        print(f"Length penalty applied to {length_penalty_count} paragraphs")

    # Technical notation penalty (always runs — no spaCy or LLM needed)
    notation_penalty_count = 0
    for filename, data in paragraphs:
        tn_score, tn_reason = score_technical_notation_penalty(data)
        if filename not in all_scores:
            all_scores[filename] = {
                "title": data.get("title", ""),
                "date": data.get("date", ""),
                "scores": {},
                "reasons": {},
                "has_llm_scores": False,
            }
        all_scores[filename]["scores"]["technical_notation_penalty"] = tn_score
        all_scores[filename]["reasons"]["technical_notation_penalty"] = tn_reason
        if tn_score < 0:
            notation_penalty_count += 1
    if notation_penalty_count:
        print(f"Technical notation penalty applied to {notation_penalty_count} paragraphs")

    # Proper-noun and rare-word penalties (always run — spaCy and wordfreq, no LLM)
    name_count = rare_count = 0
    for filename, data in paragraphs:
        entry = all_scores.setdefault(filename, {
            "title": data.get("title", ""), "date": data.get("date", ""),
            "scores": {}, "reasons": {}, "has_llm_scores": False,
        })
        for key, (score, reason) in (("proper_noun_penalty", score_proper_noun_penalty(nlp, data)),
                                     ("rare_word_penalty", score_rare_word_penalty(data))):
            entry["scores"][key] = score
            entry["reasons"][key] = reason
        name_count += entry["scores"]["proper_noun_penalty"] < 0
        rare_count += entry["scores"]["rare_word_penalty"] < 0
    if name_count:
        print(f"Proper-noun penalty applied to {name_count} paragraphs")
    if rare_count:
        print(f"Rare-word penalty applied to {rare_count} paragraphs")

    stamp_summary_fields(all_scores)
    save_scores(all_scores, _SCORES_FILE)

    # Phase 2: LLM scoring for unscored paragraphs
    # Determine which need LLM scoring
    needs_llm = []
    for filename, data in paragraphs:
        if not all_scores.get(filename, {}).get("has_llm_scores", False):
            needs_llm.append((filename, data))

    print(f"\n--- Phase 2: LLM scoring ---")
    print(f"Paragraphs needing LLM scores: {len(needs_llm)}")
    print(f"Batch size: {args.batch_size}")

    if args.dry_run:
        print("\nDry run — would score these files:")
        for fn, _ in needs_llm[:args.batch_size]:
            print(f"  {fn}")
        if len(needs_llm) > args.batch_size:
            print(f"  ... and {len(needs_llm) - args.batch_size} more in future batches")
    elif needs_llm and args.batch_size > 0:
        # Set up LLM provider: Groq default (all keys), --nim to override
        force_provider = "nim" if args.nim else None
        provider = _build_provider(force=force_provider)

        if not provider:
            print("Warning: Neither NIM_API_KEY nor GROQ_API_KEY set. Skipping LLM scoring.")
            print("Rankings will use rule-based scores only (45% weight).")
        else:
            batch = needs_llm[:args.batch_size]
            llm_scored = 0
            llm_failed = 0

            for i, (filename, data) in enumerate(batch, 1):
                print(f"  [{i}/{len(batch)}] Scoring {filename}...", end=" ", flush=True)
                start = time.time()
                try:
                    llm_result = score_with_llm(provider, data)
                    elapsed = time.time() - start

                    # Store LLM scores
                    for dim in ["connectivity", "clueability", "discovery_curve", "narrative_interest"]:
                        all_scores[filename]["scores"][dim] = llm_result[dim]["score"]
                        all_scores[filename]["reasons"][dim] = llm_result[dim]["reason"]

                    all_scores[filename]["scores"]["catalog_penalty"] = llm_result["catalog_penalty"]["score"]
                    all_scores[filename]["reasons"]["catalog_penalty"] = llm_result["catalog_penalty"]["reason"]
                    all_scores[filename]["has_llm_scores"] = True
                    all_scores[filename]["llm_provider"] = provider.name
                    llm_scored += 1

                    print(f"done ({elapsed:.1f}s)")

                    # Save checkpoint after each successful scoring
                    stamp_summary_fields(all_scores)
                    save_scores(all_scores, _SCORES_FILE)

                    # Rate limiting
                    if i < len(batch):
                        time.sleep(args.delay)

                except Exception as e:
                    elapsed = time.time() - start
                    llm_failed += 1
                    print(f"FAILED ({elapsed:.1f}s): {e}")

                    # On rate limit, stop the batch
                    if "429" in str(e) or "rate" in str(e).lower():
                        print("Rate limited — stopping batch early.")
                        break

            print(f"\nLLM scoring complete: {llm_scored} scored, {llm_failed} failed")
            remaining = len(needs_llm) - llm_scored
            if remaining > 0:
                print(f"Remaining unscored: {remaining} (run again to continue)")

    # Phase 3: Generate rankings from all available scores
    print("\n--- Phase 3: Generating rankings ---")
    rows = generate_rankings(all_scores)

    write_rankings_csv(rows, _RANKINGS_CSV)
    write_rankings_md(rows, _RANKINGS_MD)

    print(f"Rankings written to:")
    print(f"  {_RANKINGS_CSV}")
    print(f"  {_RANKINGS_MD}")

    # Summary
    good = sum(1 for r in rows if r["overall_rating"] == "good")
    okay = sum(1 for r in rows if r["overall_rating"] == "okay")
    poor = sum(1 for r in rows if r["overall_rating"] == "poor")
    full = sum(1 for r in rows if r["score_type"] == "full")
    print(f"\nRating distribution: Good={good}, Okay={okay}, Poor={poor}")
    print(f"Fully scored: {full}/{len(rows)}")


if __name__ == "__main__":
    main()
