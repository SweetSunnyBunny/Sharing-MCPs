"""Read a hand-written beat map: the shots the person wants, in their own words, against the song.

beat_map_read(song) finds the beat map in a song's folder (a ``beat_map.md``, or the note in it
whose lines start with time ranges) and gives back every beat in order: its number, start, end,
seconds, the words EXACTLY AS WRITTEN, the heading it sits under, the key frames
(``key_frames/NN_M-SS_name.png``) that fall inside it and, when the song is timed, which section
of the song it falls in. Also: gaps with no beat, overlaps (reported, never "fixed"), beats with
no key frame yet, and every line it could not read, quoted, so nothing is ever dropped silently.

Forms it reads (mixed in one file too):
  lines:  "0:00 - 0:10 text", "- 0:25 - 0:28 text", "- 2:24 - 2:28 - text", "- 03:12 - 03:17 - text",
          "4:02 -4:10 text", a single "0:30 text" (its end assumed), bare headings ("Chorus") and
          "#" headings between groups.
  a table (see BEAT_MAP_TEMPLATE.md): | Start | End | Scene | Notes |. An empty row is ignored; a
          row with only Scene (CHORUS) is a heading for the rows under it; times but no Scene is
          "not written yet"; a Start with no End ends at the next row's Start ("end assumed"), the
          last at the song's end.
  Forgiving inside cells: 0:44, 00:44, 0.44 (a phone's autocorrect: read as 0:44 and said so), 44
  (seconds), 1:05.5, stray spaces, a trailing dash, a dropped leading/trailing bar or |---| row,
  non-breaking spaces.
  A row (or a line) broken by an Enter mid-sentence: the line under a beat that has no time of its
  own is JOINED onto that beat with one space, and listed in ``joined``, only when it surely is
  the rest of it: it closes a quotation left open above, or the row above has no closing bar and
  this line carries the rest of the bars, or it starts in lower case under text that stops on a
  word no sentence ends on ("...beside the"). A heading (CHORUS, chorus again) under a
  finished-looking beat is never joined, and anything that would be a guess stays in ``unread``
  (see _continues).
Why words in a beat map are returned unchanged: when a beat quotes sung words, that tells you what
the person is seeing at that moment and why. It is not a request to put those words on screen.
Read-only: it never writes, renames or moves anything.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .common import StudioRefused, seconds_of

BEAT_EXT = (".md", ".txt")
TEMPLATE_NAME = "beat_map_template.md"
TEMPLATE_MARK = "copy this file into the song's folder"
GAP_TOLERANCE_S = 1.0          # "0:00 - 0:10" then "0:11 - 0:21" is the whole-second way of saying "next"
MIN_BEATS = 3
MIN_SHARE = 0.5                # of a file's content lines that are beats, to count as a beat map
HEADING_MAX_WORDS = 6
HEADING_MAX_CHARS = 48

# Odd spaces a phone or a word processor types, and invisible characters, read as plain spaces / nothing.
_SPACES = dict.fromkeys(map(ord, "     　\t"), " ")
_INVISIBLE = dict.fromkeys(map(ord, "​‌‍‎‏﻿⁠"), None)
_T = r"\d{1,2}[:.]\d{2}(?:\.\d+)?"
_RANGE = re.compile(rf"^({_T})\s*(?:-|–|—|to)\s*({_T})\s*(?:[-–—:]\s*)?(.*)$", re.I)
_SINGLE = re.compile(rf"^({_T})(?:\s*[-–—:]\s*|\s+)(.+)$")
_BULLET = re.compile(r"^(?:[-*•]\s+|[-*•](?=\d))")
_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_SEPARATOR_CELL = re.compile(r"^:?-{2,}:?$")
_HEADING_MD = re.compile(r"^(#{1,6})\s*(.*?)\s*#*\s*$")
_SCENE_NAMES = ("scene", "what we see", "shot", "description", "beat", "what happens")


def _clean(line: str) -> str:
    return str(line).translate(_SPACES).translate(_INVISIBLE).rstrip()


def cell_time(text) -> tuple[float, str] | None:
    """One time as a person might type it -> (seconds, how it was read). None if it isn't one.
    0:44 · 00:44 · 1:05.5 · 0.44 (autocorrect for 0:44) · 44 (seconds) · '0:44 -' · ' 0:44 '."""
    raw = _clean(text).strip().strip("-–—~ ").strip()
    if raw.lower().endswith("s") and raw[:-1].replace(".", "").replace(":", "").isdigit():
        raw = raw[:-1]
    m = re.fullmatch(r"(\d{1,2}):(\d{1,2})(\.\d+)?", raw)
    if m:
        if int(m.group(2)) >= 60:
            return None
        sec = int(m.group(2)) + (float(m.group(3)) if m.group(3) else 0.0)
        return round(int(m.group(1)) * 60 + sec, 3), ""
    m = re.fullmatch(r"(\d{1,2})\.(\d{2})", raw)
    if m and int(m.group(2)) < 60:
        return float(int(m.group(1)) * 60 + int(m.group(2))), f"read {raw} as {int(m.group(1))}:{m.group(2)}"
    m = re.fullmatch(r"\d{1,4}(?:\.\d)?", raw)
    if m:
        return float(raw), f"read {raw} as {raw} seconds"
    return None


def clock(t) -> str:
    """0:44, or 1:05.5 when there is a fraction."""
    t = max(0.0, round(float(t), 1))
    whole = int(t)
    if abs(t - whole) < 0.05:
        return f"{whole // 60}:{whole % 60:02d}"
    return f"{int(t // 60)}:{t % 60:04.1f}"


def _cells(line: str) -> list[str]:
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|"):
        body = body[:-1]
    return [c.strip() for c in body.split("|")]


def _is_heading_text(text: str) -> bool:
    words = text.split()
    return (0 < len(words) <= HEADING_MAX_WORDS and len(text) <= HEADING_MAX_CHARS
            and not text.endswith((".", ",", ";")) and not re.match(r"^\d", text))


# Words and marks no sentence ends on: text stopping on one of these was cut mid-sentence.
_DANGLING = re.compile(r"(?:[,:;\-–—]|\b(?:a|an|the|and|or|but|of|to|in|on|at|with|from|into|onto|over|under|"
                       r"for|as|by|her|his|their|its|my|your|our|while|then|that|who|which|where|when))\s*$", re.I)


def _unclosed(text: str) -> set[str]:
    """The marks left open in a beat's text: a straight quote (odd count), a curly quote or a
    bracket opened and not closed. Returned as the characters that would close them."""
    open_ = set()
    if text.count('"') % 2:
        open_.add('"')
    if text.count("“") > text.count("”"):
        open_.add("”")
    if text.count("(") > text.count(")"):
        open_.add(")")
    return open_


def _closes(tail: str, open_: set[str]) -> bool:
    quotes = '"”'
    return any(ch in tail for ch in open_ if ch == ")") or (bool(open_ & set(quotes)) and any(q in tail for q in quotes))


def _continues(target: str, tail: str, *, cut_row: bool, carries_bars: bool = False) -> str:
    """Why a line with no time is the rest of the beat above (Enter pressed mid-sentence, often on
    a phone), or '' when it is not, or when saying so would be a guess. Only ever asked of the line
    straight under a beat (no blank line between). Checked in this order:
      1. the text above left a quotation or bracket open, and this line closes it;
      2. the row above has no closing bar (it was cut), this line has no opening bar but does
         carry the rest of the row's bars, and it is not shaped like a heading (unless the
         quotation above is still open);
      3. this line starts in lower case and the text above stops on a word or mark no sentence
         ends on (a comma, a dash, "and", "the", "with"...). Stopping on any other word is not
         enough: "The last boat, alone" followed by a lower-case note is a note, so it stays unread.
    So a heading-shaped line (CHORUS, Chorus again!, chorus again) under a finished-looking beat
    is never joined, because a row with only Scene filled in is also how a heading is written."""
    tail = tail.strip()
    if not tail or cell_time(tail) or not target:
        return ""
    open_ = _unclosed(target)
    if open_ and _closes(tail, open_):
        return "it closes the quotation left open on the line above"
    if cut_row and carries_bars and (open_ or not _is_heading_text(tail)):
        return "the row above has no closing bar and this line carries the rest of it"
    if tail[:1].islower() and _DANGLING.search(target):
        return "it starts in lower case and the line above stops mid-sentence"
    return ""


def parse_beat_map(text: str) -> dict:
    """Read a beat map's text. Pure: no files. Returns beats (in file order), unread lines (quoted,
    with why), joined (lines that were the rest of the beat above, broken off by an Enter: joined
    onto it with one space, see _continues), template_text (lines of the template's own
    instructions), the title, and how many lines were content (for telling a beat map from other
    notes)."""
    lines = [_clean(l) for l in str(text or "").splitlines()]
    is_template = TEMPLATE_MARK in str(text or "").lower()
    beats: list[dict] = []
    unread: list[dict] = []
    joined: list[dict] = []
    template_text = 0
    empty_rows = 0
    heading = ""
    title = ""
    columns: list[str] | None = None
    content = 0
    table_seen = False
    last = {"no": -1, "cut": False}        # the line the last beat (or its joined tail) ended on

    def add_beat(no, start, end, words, notes=None, form="line", cols=None, scene_key=None, cut_col=None,
                 tail_col=None):
        beat = {"line_no": no, "start": start[0], "end": end[0] if end else None, "words": words,
                "heading": heading, "form": form,
                "_cols": cols or [], "_scene": scene_key, "_cut": cut_col, "_tail": tail_col or "words"}
        how = [h for h in (start[1], end[1] if end else "") if h]
        if how:
            beat["read_as"] = how
        if not words:
            beat["not_written"] = True
        if notes:
            beat["notes"] = notes
        beats.append(beat)
        last.update(no=no, cut=cut_col is not None)

    def cell_of(beat, col) -> str:
        if col == "words" or col == beat["_scene"]:
            return beat["words"]
        return (beat.get("notes") or {}).get(col, "")

    def try_join(no, tail, extras, *, ends_with_bar, carries_bars=False) -> bool:
        """Join `tail` (and any later cells, `extras`) onto the beat on the line just above."""
        if not beats or last["no"] != no - 1:
            return False
        beat = beats[-1]
        cut_row = bool(last["cut"])
        col = beat["_cut"] if cut_row else beat["_tail"]
        if col in (None, "start", "end"):
            return False
        why = _continues(cell_of(beat, col), tail, cut_row=cut_row, carries_bars=carries_bars)
        if not why:
            return False
        also = {}
        if extras and any(extras):
            cols = beat["_cols"]
            if col not in cols:
                return False
            after = cols[cols.index(col) + 1:]
            for k, v in enumerate(extras):
                if not v:
                    continue
                if k >= len(after) or after[k] in ("start", "end") or cell_of(beat, after[k]):
                    return False         # it would land on something already written: a guess
                also[after[k]] = v
        tail = tail.strip()
        if col == "words" or col == beat["_scene"]:
            beat["words"] = f"{beat['words']} {tail}".strip()
            beat.pop("not_written", None)
        else:
            beat.setdefault("notes", {})[col] = f"{cell_of(beat, col)} {tail}".strip()
        for k, v in also.items():
            if k == beat["_scene"]:
                beat["words"] = v
                beat.pop("not_written", None)
            else:
                beat.setdefault("notes", {})[k] = v
        beat.setdefault("joined_lines", []).append(no)
        row = {"line_no": no, "text": tail, "onto_beat": len(beats), "onto_line": beat["line_no"], "why": why}
        if also:
            row["also"] = also
        joined.append(row)
        last.update(no=no, cut=cut_row and not ends_with_bar)
        if not cut_row:
            beat["_tail"] = col
        return True

    for no, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped:
            continue
        if "|" in stripped:
            table_seen = True
            cells = _cells(stripped)
            if all(_SEPARATOR_CELL.match(c) or not c for c in cells) and any(_SEPARATOR_CELL.match(c) for c in cells):
                continue
            low = [c.lower() for c in cells]
            if "start" in low and ("end" in low or any(n in low for n in _SCENE_NAMES)):
                columns = low
                continue
            cols = columns or ["start", "end", "scene", "notes"]
            raw = list(cells)
            if len(cells) > len(cols):
                cells = cells[:len(cols) - 1] + [" | ".join(cells[len(cols) - 1:])]
            cells += [""] * (len(cols) - len(cells))
            row = dict(zip(cols, cells))
            scene_key = next((k for k in cols if k in _SCENE_NAMES), cols[2] if len(cols) > 2 else None)
            s_text, e_text = row.get("start", ""), row.get("end", "")
            scene = row.get(scene_key, "") if scene_key else ""
            notes = {k: v for k, v in row.items() if k not in ("start", "end", scene_key) and v}
            if not any(cells):
                empty_rows += 1
                continue
            # A broken row: the rest of the beat above, cut off by an Enter (see _continues).
            if not stripped.startswith("|") and raw and not cell_time(raw[0]):
                if try_join(no, raw[0], raw[1:], ends_with_bar=stripped.endswith("|"),
                            carries_bars=True):
                    continue
            elif stripped.startswith("|"):
                filled = [(k, c) for k, c in zip(cols, cells) if c]
                if len(filled) == 1 and not cell_time(filled[0][1]) and filled[0][0] != "end":
                    if try_join(no, filled[0][1], [], ends_with_bar=True):
                        continue
            content += 1
            s, e = cell_time(s_text) if s_text else None, cell_time(e_text) if e_text else None
            if s_text and s is None:
                unread.append({"line_no": no, "text": stripped, "why": f"the Start '{s_text}' isn't a time"})
                continue
            if e_text and e is None:
                unread.append({"line_no": no, "text": stripped, "why": f"the End '{e_text}' isn't a time"})
                continue
            if not s and not e:
                if scene:
                    heading = scene
                    content -= 1
                else:
                    unread.append({"line_no": no, "text": stripped, "why": "a note with no time and no scene"})
                continue
            if not s:
                unread.append({"line_no": no, "text": stripped, "why": "it has an End but no Start"})
                continue
            # Which cell the row ends in: the one an Enter would have cut (no closing bar), and
            # the last one written in (where a closing quotation would land).
            cut_col = cols[min(len(raw), len(cols)) - 1] if not stripped.endswith("|") else None
            tail_col = next((k for k in reversed(cols) if row.get(k) and k not in ("start", "end")), None)
            add_beat(no, s, e, scene, notes, form="table", cols=cols, scene_key=scene_key,
                     cut_col=cut_col, tail_col=tail_col)
            continue
        if _RULE.match(stripped):
            continue
        md = _HEADING_MD.match(stripped)
        if md:
            if len(md.group(1)) == 1 and not title:
                title = md.group(2)
            else:
                heading = md.group(2).strip("*_ ")
            continue
        body = _BULLET.sub("", stripped).strip()
        m = _RANGE.match(body)
        if m:
            s, e = cell_time(m.group(1)), cell_time(m.group(2))
            content += 1
            if s is None or e is None:
                unread.append({"line_no": no, "text": stripped, "why": "one of its times isn't a time"})
                continue
            add_beat(no, s, e, m.group(3).strip())
            continue
        m = _SINGLE.match(body)
        if m and cell_time(m.group(1)):
            content += 1
            add_beat(no, cell_time(m.group(1)), None, m.group(2).strip())
            continue
        if is_template and not beats and not table_seen:
            template_text += 1
            continue
        plain = body.strip("*_ ").strip()
        # A wrapped second line of the beat above (line form, or a table row cut in its last
        # cell). Never a bulleted or **bold** line: those are written that way on purpose.
        if body == stripped and plain == body and try_join(
                no, stripped, [], ends_with_bar=False):
            continue
        if _is_heading_text(plain):
            heading = plain
            continue
        content += 1
        unread.append({"line_no": no, "text": stripped, "why": "no time range at its start"})
    for beat in beats:
        for key in ("_cols", "_scene", "_cut", "_tail"):
            beat.pop(key, None)
    return {"beats": beats, "unread": unread, "joined": joined, "title": title, "template_text": template_text,
            "empty_rows": empty_rows, "content_lines": content, "is_template": is_template,
            "table": table_seen}


def looks_like_beat_map(text: str) -> bool:
    """Most of its lines are beats (or it is a Start/End table): a beat map, never lyrics."""
    read = parse_beat_map(text)
    beats = len(read["beats"])
    if read["table"] and (beats or read["is_template"]):
        return True
    return beats >= MIN_BEATS and beats >= MIN_SHARE * max(1, read["content_lines"])


def _candidates(folder: Path) -> list[tuple[int, int, Path, str]]:
    out = []
    try:
        files = sorted(p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in BEAT_EXT)
    except OSError:
        return []
    for p in files:
        name = p.name.lower()
        if "lyric" in name or name == TEMPLATE_NAME or "template" in name or name.startswith("story_beats"):
            continue
        try:
            text = p.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        named = re.sub(r"[\s_-]+", "_", p.stem.lower()).startswith("beat_map")
        if named or looks_like_beat_map(text):
            out.append((0 if named else 1, -len(parse_beat_map(text)["beats"]), p, text))
    return sorted(out, key=lambda c: (c[0], c[1], c[2].name))


def find_beat_map(folder) -> Path | None:
    found = _candidates(Path(folder)) if folder else []
    return found[0][2] if found else None


def _sections(lines: list[dict], start: float, end: float) -> list[str]:
    """The sections of the timed lines sung (even partly) inside [start, end). A beat in an
    instrumental stretch gets none."""
    seen: list[str] = []
    for l in lines:
        if "start" not in l:
            continue
        a = float(l["start"])
        b = max(a, float(l.get("end", a)))
        if a < end and b > start:
            name = str(l.get("section") or "").strip()
            if name and name not in seen:
                seen.append(name)
    return seen


def read_beats(text: str, *, total: float | None = None, frames: list[dict] | None = None,
               lines: list[dict] | None = None) -> dict:
    """The parsed beats, numbered, with ends assumed where the writer left them out, gaps, overlaps
    and key frames. Pure: give it the song's length, its key frames and its timed lines if known.
    frames: [{"seconds": float, "path": str}, ...] (songs.key_frame_times)."""
    read = parse_beat_map(text)
    beats = read["beats"]
    for k, b in enumerate(beats, 1):
        b["n"] = k
    for k, b in enumerate(beats):
        if b["end"] is not None:
            continue
        nxt = next((c["start"] for c in beats[k + 1:] if c["start"] > b["start"]), None)
        if nxt is not None:
            b["end"], b["end_assumed"] = nxt, "from the next row's start"
        elif total:
            b["end"], b["end_assumed"] = float(total), "runs to the end of the song"
        else:
            b["end_assumed"] = "unknown: no later row and the song's length isn't known"
    out_beats = []
    for b in beats:
        row = {"n": b["n"], "start": clock(b["start"]), "end": clock(b["end"]) if b["end"] is not None else "",
               "seconds": round(b["end"] - b["start"], 1) if b["end"] is not None else None,
               "words": b["words"]}
        if b["heading"]:
            row["heading"] = b["heading"]
        for key in ("not_written", "end_assumed", "read_as", "notes", "joined_lines"):
            if b.get(key):
                row[key] = b[key]
        if b["end"] is not None and b["end"] < b["start"]:
            row["problem"] = "its end is before its start"
        row["line_no"] = b["line_no"]
        row["_s"], row["_e"] = b["start"], b["end"]
        out_beats.append(row)
    timed = sorted((b for b in out_beats if b["_e"] is not None and b["_e"] >= b["_s"]),
                   key=lambda b: (b["_s"], b["n"]))
    gaps, overlaps = [], []
    cursor, holder = 0.0, None
    for b in timed:
        if b["_s"] - cursor > GAP_TOLERANCE_S:
            gaps.append({"from": clock(cursor), "to": clock(b["_s"]), "seconds": round(b["_s"] - cursor, 1)})
        if holder is not None and b["_s"] < cursor - 0.001:
            overlaps.append({"beats": [holder["n"], b["n"]], "from": clock(b["_s"]),
                             "to": clock(min(cursor, b["_e"])), "seconds": round(min(cursor, b["_e"]) - b["_s"], 1)})
        if b["_e"] > cursor:
            cursor, holder = b["_e"], b
    if total and total - cursor > GAP_TOLERANCE_S and timed:
        gaps.append({"from": clock(cursor), "to": clock(total), "seconds": round(total - cursor, 1),
                     "at": "after the last beat, to the end of the song"})
    frames = list(frames or [])
    used = set()
    last_end = max((b["_e"] for b in timed), default=None)
    for b in out_beats:
        if b["_e"] is None:
            continue
        inside = [f for f in frames if b["_s"] <= f["seconds"] < b["_e"]
                  or (f["seconds"] == b["_e"] == last_end)]
        b["key_frames"] = [Path(f["path"]).name for f in inside]
        used.update(f["path"] for f in inside)
        if lines:
            b["in_song"] = _sections(lines, b["_s"], b["_e"])
    no_frame = [b["n"] for b in out_beats if b["_e"] is not None and not b.get("key_frames")] if frames else []
    outside = [Path(f["path"]).name for f in frames if f["path"] not in used]
    for b in out_beats:
        b.pop("_s")
        b.pop("_e")
    return {"beats": out_beats, "gaps": gaps, "overlaps": overlaps, "without_key_frame": no_frame,
            "key_frames_outside": outside, "unread": read["unread"], "joined": read["joined"],
            "title": read["title"],
            "empty_rows": read["empty_rows"], "template_text": read["template_text"],
            "not_written": [b["n"] for b in out_beats if b.get("not_written")],
            "end_assumed": [b["n"] for b in out_beats if b.get("end_assumed")]}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _key_frames(folder: Path) -> list[dict]:
    """The song folder's timed key frames, as [{seconds, path}] (from songs.key_frame_times)."""
    from . import songs
    out = []
    for f in songs.key_frame_times(folder) or []:
        secs = f.get("seconds", f.get("start", f.get("time")))
        path = f.get("path") or f.get("file") or f.get("clip")
        if secs is None or not path:
            continue
        out.append({"seconds": float(secs), "path": str(path)})
    return out


def read_beat_map(song: str) -> dict:
    """Find the beat map in the song's folder and read it. Never writes anything."""
    from . import songs
    folder, audio, title = songs.find_home(song)
    if folder is None:
        raise StudioRefused(f"No song folder matches '{song}', so there is no beat map to read. "
                            f"song_find() lists the songs and their folders.")
    found = _candidates(folder)
    if not found:
        raise StudioRefused(f"{Path(folder).name} has no beat map yet: no note in it whose lines start with a "
                            f"time range, and no Start/End table. Copy BEAT_MAP_TEMPLATE.md from the studio's "
                            f"folder into the song's folder as beat_map.md and fill it in.")
    path, text = found[0][2], found[0][3]
    total = None
    lines = None
    if audio is not None:
        total = seconds_of(audio) or None
        try:
            cache = songs.cache_dir(audio, title)
            lines = json.loads((cache / "song.lines.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, StudioRefused):
            lines = None
    frames = _key_frames(Path(folder))
    read = read_beats(text, total=total, frames=frames, lines=lines)
    n = len(read["beats"])
    says = [f"{_plural(n, 'beat')} in {path.name}"]
    if read["not_written"]:
        says.append(f"{len(read['not_written'])} not written yet")
    if read["gaps"]:
        says.append(f"{_plural(len(read['gaps']), 'gap')} with no beat")
    if read["overlaps"]:
        says.append(f"{_plural(len(read['overlaps']), 'overlap')} (left as written)")
    if frames:
        says.append(f"{len(read['without_key_frame'])} without a key frame yet")
    if read["end_assumed"]:
        says.append(f"{len(read['end_assumed'])} with the end assumed")
    if read["joined"]:
        onto = list(dict.fromkeys(j["onto_beat"] for j in read["joined"]))
        beats_words = (f"beat {onto[0]}" if len(onto) == 1
                       else "beats " + ", ".join(map(str, onto[:-1])) + f" and {onto[-1]}")
        says.append(f"{_plural(len(read['joined']), 'broken line')} joined onto {beats_words} (quoted in joined)")
    if read["unread"]:
        says.append(f"{_plural(len(read['unread']), 'line')} I could not read (quoted in unread)")
    out = {"ok": True, "song": title, "folder": str(folder), "beat_map": str(path),
           "audio": str(audio) if audio else "", "song_seconds": total, "count": n,
           "says": "; ".join(says) + ".", **read,
           "timed_song": lines is not None,
           "note": ("The words are given exactly as written. Where a beat quotes sung words, that tells you "
                    "what the writer sees at that moment and why: it is not a request to show those words "
                    "on screen.")}
    if len(found) > 1:
        out["also_found"] = [str(c[2]) for c in found[1:4]]
    if not lines and audio is not None:
        out["in_song_note"] = "The song isn't timed yet, so in_song (which part of the song each beat is in) is left out."
    out["next_step"] = ("shot_map(song, shots='beat_map') plans the shot map on these beats"
                        + (" once the overlaps are settled." if read["overlaps"] else ".")
                        + " This never writes to the song's folder.")
    return out


def beat_map_read(identity: str = "", song: str = "") -> dict:
    return read_beat_map(song)


def beat_spans(song: str, total: float) -> list[dict]:
    """The beats as shot-map spans [{name, start, end}]. Refuses on overlaps: shots take turns, and
    which beat wins is the writer's to say."""
    read = read_beat_map(song)
    if read["overlaps"]:
        o = read["overlaps"][0]
        raise StudioRefused(f"The beat map has {_plural(len(read['overlaps']), 'overlap')} (beats {o['beats'][0]} "
                            f"and {o['beats'][1]} share {o['from']} to {o['to']}), and a shot map's blocks take "
                            f"turns. Ask which is meant, or pass shots=[{{name, start, end}}] yourself.")
    spans = []
    for b in read["beats"]:
        if not b["end"]:
            raise StudioRefused(f"Beat {b['n']} has no end and the song's length isn't known.")
        start = cell_time(b["start"])[0]
        end = min(cell_time(b["end"])[0], total)
        if end <= start:
            continue
        label = b["words"] or "not written yet"
        spans.append({"name": f"{b['n']}. {label}"[:60], "start": start, "end": end})
    return spans


def register(mcp) -> None:
    import asyncio
    from .core_tools import refusing

    @mcp.tool(name="beat_map_read", annotations={"readOnlyHint": True})
    @refusing("Not read: ")
    async def beat_map_read_tool(identity: str = "", song: str = "") -> dict:
        """READ A BEAT MAP: the shots the person wants, in their own words, beat by beat.

        Words to reach for: read the beat map, what shots do they want, what happens at 1:20, the
        shot list for the video, the beats they wrote, timings for the music video, directions.
        song: a few words of the title, the song's path, or its folder's name.
        Finds the beat map in the song's folder (beat_map.md, or the note whose lines start with
        times; never the lyrics or story notes) and returns every beat: n, start, end, seconds,
        words (exactly as written), heading (Chorus...), key_frames (timed key frames inside it)
        and in_song (which part of the song, when it is timed). Also gaps, overlaps (left as
        written), without_key_frame, not_written (rows not filled in yet), end_assumed, and unread:
        every line it could not read, quoted.
        joined: lines an Enter broke off the beat above (no time of their own, and surely the rest
        of it: closing an open quotation, carrying the rest of a cut row, or lower case under a
        beat stopping on "and", "the", a comma...), joined onto it with one space: line_no, text,
        onto_beat.
        Headings are never joined; anything that would be a guess stays in unread.
        Where a beat quotes sung words, that says what is seen then; it does not ask for words on
        screen. Read-only: it never writes to the song's folder.
        identity: who is asking (any name).
        """
        return await asyncio.to_thread(read_beat_map, song)
