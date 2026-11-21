"""Custom-word pronunciation: say invented words the way their dictionary says.

# ANAM GUIDE: CUSTOM WORD PRONUNCIATION
# What: Before any reply is spoken aloud (ElevenLabs <voice> cards, voice playback,
#   live calls, Kokoro), swaps each word of a custom or invented vocabulary for the
#   pronunciation written beside it in a PolyGlot dictionary file (.pgd). A word
#   saved as "zorva" with pronunciation "ZOR-vah" reaches the voice as
#   "ZOR-vah", so the voice never has to guess.
# Called by: services/elevenlabs_tts.py (_clean_for_speech), which every Anam
#   speech road passes through.
# Edit here when: a custom word is said wrong (fix the pronunciation in PolyGlot
#   first; this file reads it live), or a real-language word needs leaving alone.
# Source of truth: config.HOUSE_TONGUE_PGD (env ANAM_HOUSE_TONGUE_PGD), a PolyGlot
#   .pgd file. Re-read whenever the file changes, so a word saved in PolyGlot is
#   spoken right on the very next voice card. Nothing to sync. With no file at that
#   path, text is spoken exactly as written.
#
# Why respell here rather than in ElevenLabs' own pronunciation dictionaries:
# their docs only promise alias rules on older models and say nothing for v3/v4,
# and an app-side swap costs nothing, works on every model and on Kokoro too, and
# needs no upload step each time a word is added.
#
# Real-language words are NOT respelled: ElevenLabs says real words from other
# languages better as their real spelling, with the accent. Words listed in
# _LEAVE_ALONE are skipped when the dictionary is read.
"""

from __future__ import annotations

import logging
import re
import threading
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

log = logging.getLogger(__name__)

# Real-language words that may appear in the dictionary but should be kept whole.
# ElevenLabs already says these properly, and respelling would flatten the accent.
# Empty by default; add lowercase words here if your dictionary holds any.
_LEAVE_ALONE: frozenset[str] = frozenset()

# Real words, spelled with their real accents, that a fold must never respell.
# Folding runs both ways: if a SHORT bare custom word ("cafe") is ever saved, a
# real accented word ("café") folds onto it and would start reaching the voice
# as a custom word. Every real root named in PolyGlot's etymology is added live
# from the file, so this list only has to hold real words the dictionary does
# not mention. Empty by default; add lowercase accented words here if needed.
# An EXACT custom spelling still wins: a word saved in the dictionary with that
# very spelling is treated as a custom word.
_REAL_WORDS: frozenset[str] = frozenset()

_lock = threading.Lock()
_cache: dict = {"key": None, "pattern": None, "table": {}, "folded": {}, "real": frozenset()}
_warned = False


# Accents. A custom word may be saved with an accent mark ("kelím") or
# without one ("kelim"). Whichever way it is saved, the word must still
# reach the voice when it is typed the other way, or when a phone sends the á
# as two characters (a + combining accent). The mark is for the eye; the
# mouth says one word.
# So matching runs on a folded copy of the text, the same length as the text,
# and the swap cuts the original at the same places.
def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def _fold(s: str) -> str:
    """Drop accent marks letter by letter: 'kelím' -> 'kelim'. Same length out."""
    out = []
    for ch in s:
        bare = "".join(
            c for c in unicodedata.normalize("NFD", ch) if not unicodedata.combining(c)
        )
        out.append(bare if len(bare) == 1 else ch)
    return "".join(out)


def _pgd_path() -> Path:
    import config

    return Path(getattr(config, "HOUSE_TONGUE_PGD"))


def _read_table(path: Path) -> dict[str, str]:
    """conword (lowercased) -> its pronunciation, from the .pgd zip."""
    with zipfile.ZipFile(path) as zf:
        xml_bytes = zf.read("PGDictionary.xml")
    root = ET.fromstring(xml_bytes)
    table: dict[str, str] = {}
    for word in root.iter("word"):
        con = (word.findtext("conWord") or "").strip()
        pron = (word.findtext("pronunciation") or "").strip()
        if not con or not pron:
            continue
        con = _nfc(con).lower()
        if con in _LEAVE_ALONE:
            continue
        table[con] = pron
    return table


def _read_real_words(path: Path) -> frozenset[str]:
    """The real-language roots named in PolyGlot's etymology, plus _REAL_WORDS.

    Only the word itself is kept: 'Tōkyō (東京)' gives 'tōkyō' and '東京'.
    """
    with zipfile.ZipFile(path) as zf:
        xml_bytes = zf.read("PGDictionary.xml")
    root = ET.fromstring(xml_bytes)
    real = set(_REAL_WORDS)
    for node in root.iter("EtymologyExternalWordValue"):
        value = _nfc((node.text or "").strip()).lower()
        for part in re.split(r"[()]", value):
            part = re.sub(r"\s+", " ", part).strip()
            if part:
                real.add(part)
    return frozenset(real)


def _folded_table(table: dict[str, str]) -> dict[str, str]:
    """Bare spelling -> pronunciation, only where the bare spelling is unambiguous."""
    folded: dict[str, str] = {}
    clash: set[str] = set()
    for con, pron in table.items():
        bare = _fold(con)
        if bare in folded and folded[bare] != pron:
            clash.add(bare)
        folded.setdefault(bare, pron)
    for bare in clash:
        folded.pop(bare, None)
    return folded


def _compiled() -> tuple[re.Pattern | None, dict[str, str], dict[str, str], frozenset[str]]:
    path = _pgd_path()
    try:
        stat = path.stat()
    except OSError:
        return None, {}, {}, frozenset()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    with _lock:
        if _cache["key"] == key:
            return (_cache["pattern"], _cache["table"], _cache.get("folded", {}),
                    _cache.get("real", frozenset()))
        table = _read_table(path)
        folded = _folded_table(table)
        real = _read_real_words(path)
        pattern = None
        if table:
            # Longest first, so a two-word phrase wins over its first word alone.
            words = sorted(table, key=len, reverse=True)
            alternation = "|".join(
                r"\s+".join(re.escape(part) for part in _fold(w).split())
                for w in words
            )
            # Bracketed [expression tags] are matched first and kept untouched.
            pattern = re.compile(
                r"(\[[^\[\]]*\])|(?<![\w-])(" + alternation + r")(?![\w-])",
                re.IGNORECASE,
            )
        _cache.update(key=key, pattern=pattern, table=table, folded=folded, real=real)
        return pattern, table, folded, real


def real_word_collisions() -> list[tuple[str, str]]:
    """(custom word, real word) pairs that fold alike but are spelled differently.

    These are the words the voice is now protecting. Run it after adding a
    short word: python -m services.house_tongue_voice
    """
    _pattern, table, _folded, real = _compiled()
    found = []
    for con in sorted(table):
        bare = _fold(con)
        for word in sorted(real):
            if word != con and _fold(word) == bare:
                found.append((con, word))
    return found


def speak_house_words(text: str) -> str:
    """Respell custom dictionary words with their saved pronunciations. Never raises."""
    global _warned
    if not text:
        return text
    try:
        pattern, table, folded, real = _compiled()
    except Exception:
        if not _warned:
            log.warning("Custom pronunciation dictionary unreadable; speaking words as written", exc_info=True)
            _warned = True
        return text
    if pattern is None:
        return text

    # One form for every accent, so an á sent as a + combining mark still matches.
    text = _nfc(text)
    out = []
    last = 0
    for m in pattern.finditer(_fold(text)):
        start, end = m.span()
        original = text[start:end]
        out.append(text[last:start])
        if m.group(1) is not None:
            out.append(original)
        else:
            found = re.sub(r"\s+", " ", original).lower()
            if found in table:
                out.append(table[found])
            elif found in real:
                # A real word, typed with its real spelling: never folded away.
                out.append(original)
            else:
                out.append(folded.get(_fold(found), original))
        last = end
    out.append(text[last:])
    return "".join(out)


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    pairs = real_word_collisions()
    if not pairs:
        print("No custom word folds onto a real word. Clear.")
    for custom, word in pairs:
        print(f"{custom!r} folds like the real word {word!r}: the real spelling stays real.")
