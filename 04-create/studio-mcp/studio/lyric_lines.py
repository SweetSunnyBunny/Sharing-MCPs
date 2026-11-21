"""Turn a lyric sheet plus word timings into timed LINES (one on-screen line each).

The sheet is plain text: one sung line per line, with optional ``[Verse]`` / ``[Chorus]``
lines, which are kept as section names and never sung. A line in (parentheses) is treated as
sung; delete sound cues such as ``(thunder)`` from the sheet if they should not be on screen.

Word timings come from the timing worker's ``timing.json``
(``{"word_timings": [{"word", "start", "end", "score"}]}``).

Alignment of the sheet's words to the timed words is difflib over normalised words, so a
missed or repeated word does not shift every later line. Every line reports how many of its
words were found (``cover``): low cover means check that line by ear, never trust it blind.
"""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

SQUASHED_WORDS_PER_S = 6     # nobody sings six or more words a second: the timing was squashed


def norm(w: str) -> str:
    return re.sub(r"[^a-z0-9']", "", str(w).lower().replace("’", "'"))


def line_tokens(text: str) -> list[str]:
    """Words of one lyric line, without gluing punctuation-separated words together."""
    text = str(text).lower().replace("’", "'").lstrip("﻿")
    return [norm(t) for t in re.findall(r"[a-z0-9]+(?:['-][a-z0-9]+)*", text)]


def load_words(timing: dict | list) -> list[tuple[str, float, float]]:
    d = timing
    if isinstance(d, dict) and "word_timings" in d:
        d = d["word_timings"]
    if not isinstance(d, list):
        raise ValueError("timing must be a list or hold a word_timings list")
    out = []
    for item in d:
        if {"word", "start", "end"} <= set(item):
            out.append((item["word"], float(item["start"]), float(item["end"])))
    return [(norm(w), s, e) for w, s, e in out if norm(w)]


def load_lines(sheet: str) -> list[dict]:
    lines, section = [], ""
    for raw in str(sheet).splitlines():
        s = raw.strip()
        if not s or s.startswith("```"):
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s.strip("[]").split(":")[0].strip()
            continue
        sung = s.strip("()") if s.startswith("(") and s.endswith(")") else s
        toks = line_tokens(sung)
        if toks:
            lines.append({"section": section, "text": s, "toks": toks})
    return lines


def lrc_time(t: float) -> str:
    return f"[{int(t // 60):02d}:{t % 60:05.2f}]"


def align(sheet: str, timing: dict | list) -> list[dict]:
    """[{section, text, cover, start?, end?, check?}] for every sung line of the sheet."""
    words, lines = load_words(timing), load_lines(sheet)
    flat = [(i, t) for i, ln in enumerate(lines) for t in ln["toks"]]
    sm = difflib.SequenceMatcher(None, [t for _, t in flat], [w for w, _, _ in words], autojunk=False)
    hit = {}
    for a, b, n in sm.get_matching_blocks():
        for k in range(n):
            hit[a + k] = b + k
    out, pos = [], 0
    for ln in lines:
        idx = [hit[p] for p in range(pos, pos + len(ln["toks"])) if p in hit]
        pos += len(ln["toks"])
        rec = {"section": ln["section"], "text": ln["text"], "cover": round(len(idx) / len(ln["toks"]), 2)}
        if idx:
            rec["start"], rec["end"] = words[min(idx)][1], words[max(idx)][2]
            pace = len(ln["toks"]) / max(rec["end"] - rec["start"], 0.01)
            if pace > SQUASHED_WORDS_PER_S:
                rec["check"] = f"{pace:.0f} words/s - timing squashed, check by ear"
        out.append(rec)
    return out


def write_lrc(path: Path, lines: list[dict]) -> Path:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for r in lines:
            if "start" in r:
                fh.write(f"{lrc_time(float(r['start']))}{r['text']}\n")
    return Path(path)


def build(sheet_path: Path, timing_path: Path, out_stem: Path) -> list[dict]:
    """Write <out_stem>.lines.json and <out_stem>.lrc. Returns the lines."""
    sheet = Path(sheet_path).read_text(encoding="utf-8-sig")
    timing = json.loads(Path(timing_path).read_text(encoding="utf-8"))
    lines = align(sheet, timing)
    Path(str(out_stem) + ".lines.json").write_text(json.dumps(lines, ensure_ascii=False, indent=1),
                                                    encoding="utf-8")
    write_lrc(Path(str(out_stem) + ".lrc"), lines)
    return lines
