"""Music videos from shots: plan them on the song's real timing, then assemble them into one project.

  shot_map              a timed song becomes a plain-markdown shot map (one block per section, or one
                        per beat of the beat map in the song's folder) plus shots.json for the assembler.
  music_video_assemble  your shots (videos or stills) and the song become ONE HyperFrames project, with
                        the lyric look on top if you like. It is checked by HyperFrames (0 errors, or
                        the folder is taken down again and the findings quoted) and NOT rendered:
                        snapshot it with film_look, then render it with film_render_start.

Every check that can refuse runs before anything is copied: an untimed song asked for words, a clip
that can't be read, overlapping shots, a shot past the end of the song. Nothing is overwritten:
another version is another project (hf-mv-<title>-v2).
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

from . import config
from . import hyperframes as hf
from .common import (IMAGE_EXT, VIDEO_EXT, StudioRefused, clock_tenths, dash_slug, maker as maker_label,
                     next_free, plain_word, readable, seconds_of, slug, writable)

MAX_SHOTS = 200
STILL_EXT = IMAGE_EXT - {".gif"}
SHOTS_WORDS = ("beat_map",)   # shot_map's shots may be this word instead of a list

MV_STYLE = """      .shot { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; }
      .still { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; }
      #mvveil { position: absolute; inset: 0;
                background: linear-gradient(180deg, rgba(8,12,18,0) 55%, rgba(8,12,18,0.45) 100%); }
"""


def _bars(downbeats: list[float], start: float, end: float) -> int:
    return sum(1 for d in downbeats if start - 0.05 <= float(d) < end - 0.05)


def _timed(song: str):
    from . import songs
    audio, title, cache, lines = songs.timed_song(song)
    total = seconds_of(audio)
    if total <= 0:
        raise StudioRefused(f"I can't read how long {audio.name} is.")
    return audio, title, cache, lines, total


def check_spans(spans: list[dict], total: float, what: str = "shots") -> list[dict]:
    """[{name?, start, end}] sorted, inside the song, not overlapping."""
    out = []
    for i, s in enumerate(spans):
        if not isinstance(s, dict):
            raise StudioRefused(f"Each of the {what} should be an object like {{start, end}}.")
        try:
            start, end = float(s.get("start")), float(s.get("end"))
        except (TypeError, ValueError):
            raise StudioRefused(f"{what} #{i + 1} needs a start and an end in seconds.") from None
        if start < 0 or end <= start:
            raise StudioRefused(f"{what} #{i + 1} should end after it starts ({start:g} to {end:g}).")
        if end > total + 0.05:
            raise StudioRefused(f"{what} #{i + 1} ends at {clock_tenths(end)}, past the end of the song "
                                f"({clock_tenths(total)}).")
        out.append({"name": str(s.get("name") or f"shot {i + 1}")[:60], "start": round(start, 3),
                    "end": round(min(end, total), 3)})
    out.sort(key=lambda s: s["start"])
    for a, b in zip(out, out[1:]):
        if b["start"] < a["end"] - 0.001:
            raise StudioRefused(f"'{a['name']}' ({clock_tenths(a['start'])} to {clock_tenths(a['end'])}) overlaps "
                                f"'{b['name']}' (from {clock_tenths(b['start'])}). Shots take turns.")
    return out


def song_sections(lines: list[dict], total: float, downbeats: list[float], flagged: set,
                  shots: list[dict] | None = None) -> list[dict]:
    """Blocks of the song with their lines. Default: one block per [Section] run, the first from 0:00
    and each running until the next begins. With shots: the blocks are those spans."""
    from . import songs
    timed = songs.lines_for_props(lines, total)
    rows = [{"text": t["text"], "section": t.get("section") or "", "start": t["start"],
             "guessed": bool(t.get("guessed")), "flagged": t["text"] in flagged} for t in timed]
    if shots:
        blocks = [dict(s, lines=[r for r in rows if s["start"] - 0.001 <= r["start"] < s["end"]]) for s in shots]
    else:
        runs: list[dict] = []
        for r in rows:
            if not runs or r["section"] != runs[-1]["section_raw"]:
                runs.append({"section_raw": r["section"], "start": r["start"], "lines": []})
            runs[-1]["lines"].append(r)
        names = [r["section_raw"] or "Section" for r in runs]
        seen: dict[str, int] = {}
        for i, run_ in enumerate(runs):
            base = names[i]
            seen[base] = seen.get(base, 0) + 1
            run_["name"] = (f"{base} {seen[base]}" if names.count(base) > 1 else base).upper()
            run_["start"] = 0.0 if i == 0 else run_["start"]
            run_["end"] = runs[i + 1]["start"] if i + 1 < len(runs) else total
            run_.pop("section_raw")
        blocks = runs
    for b in blocks:
        b["start"], b["end"] = round(b["start"], 3), round(b["end"], 3)
        b["seconds"] = round(b["end"] - b["start"], 1)
        b["bars"] = _bars(downbeats, b["start"], b["end"])
        b["clip"] = ""
    return blocks


def _unsheeted_in(block: dict, unsheeted: list[dict]) -> list[dict]:
    return [r for r in unsheeted if float(r["from"]) < block["end"] and float(r["to"]) > block["start"]]


NOT_CHECKED = ("The check for singing with no words on the sheet hasn't run on this song yet (song_prepare "
               "runs it), so an extra chorus could still be hiding.")


def shot_map_markdown(*, title: str, maker: str, song: Path, total: float, bars: int, blocks: list[dict],
                      flagged: list[str], unsheeted: list[dict] | None, when: str, check_note: str = "") -> str:
    out = [f"# {title}: Shot Map (timed)",
           f"*Made by {maker} from the song's own timing, {when}.*",
           f"*Song: {song.name}, {clock_tenths(total)} long, {bars} bars.*", "", "**Check before you plan:**"]
    warn = []
    if flagged:
        warn.append("These lines' times may be wrong. The checker flagged them, so check by ear before you "
                    "plan a shot on them:")
        warn += [f'  - "{t}"' for t in flagged[:12]]
    if unsheeted:
        warn.append("There is singing with no words on the sheet, so no line is timed there:")
        warn += [f"  - {clock_tenths(r['from'])} to {clock_tenths(r['to'])}" for r in unsheeted]
    elif unsheeted is None:
        warn.append(check_note or NOT_CHECKED)
    out += [(w if w.startswith("  - ") else f"- {w}") for w in warn] or ["- Nothing flagged; every line's time looks honest."]
    out += ["", "**[CHECK]** = a line whose time the checker doubts.",
            "**[SIGNED]** = add this to what the person you are making it with has approved (nothing in a fresh map is).",
            "Everything else is a suggestion. Fill each *shot:* with what the camera sees.",
            "*(Times are when each line starts. Each section runs until the next one begins.)*", "", "---", ""]
    for b in blocks:
        out.append(f"## {b['name']} · {clock_tenths(b['start'])} – {clock_tenths(b['end'])} · {b['seconds']:g} s · "
                   f"{b['bars']} bar{'' if b['bars'] == 1 else 's'}")
        out.append("**Shot:** ")
        gaps = _unsheeted_in(b, unsheeted or [])
        if not b["lines"] and not gaps:
            out.append("*(no words here: instrumental)*")
        items = [(line["start"], "line", line) for line in b["lines"]] + [(float(r["from"]), "gap", r) for r in gaps]
        for _at, kind, item in sorted(items, key=lambda x: x[0]):
            if kind == "gap":
                out.append(f"*(singing with no words on the sheet {clock_tenths(item['from'])}-"
                           f"{clock_tenths(item['to'])})*: shot: ")
                continue
            marks = (" **[CHECK]**" if item["flagged"] else "") + (" *(time guessed)*" if item["guessed"] else "")
            out.append(f'*"{item["text"]}"* `{clock_tenths(item["start"])}`{marks}: shot: ')
        out.append("")
    out += ["---", "*Next: put a clip on each section in shots.json (its `clip` field), then "
                   "music_video_assemble(song, title, shots='<path to shots.json>').*", ""]
    return "\n".join(out)


def shot_map(identity: str, song: str, title: str = "", shots: list | str | None = None) -> dict:
    from . import songs
    who = maker_label(identity)
    from_beats = False
    if isinstance(shots, str) and shots.strip():
        word = plain_word(shots).replace(" ", "_")
        if word not in SHOTS_WORDS:
            raise StudioRefused(f"shots should be a list of {{name, start, end}}, or 'beat_map' for the song "
                                f"folder's own beat map, not '{shots}'.")
        from_beats = True
    elif isinstance(shots, str):
        shots = None
    audio, song_title, cache, lines, total = _timed(song)
    timing = json.loads((cache / "timing.json").read_text(encoding="utf-8")) if (cache / "timing.json").is_file() else {}
    downbeats = [float(d) for d in timing.get("downbeats", [])]
    if from_beats:
        from . import beats
        shots = beats.beat_spans(str(audio), total)
    spans = check_spans(shots, total, "shots") if shots else None
    # the same best-effort singing check the lyric video runs, so a map never says "none" for a
    # song whose check simply never ran
    songs.ensure_checked(cache)
    flagged = list(songs.check_fields(cache).get("weak_lines") or [])
    check_note = ""
    check_path = cache / "song.check.json"
    check = {}
    if check_path.is_file():
        try:
            check = json.loads(check_path.read_text(encoding="utf-8"))
        except ValueError:
            check = {"error": "song.check.json isn't readable"}
    if not check_path.is_file():
        unsheeted = None
        check_note = NOT_CHECKED
    elif check.get("error"):
        unsheeted = None
        check_note = (f"The check for singing with no words on the sheet could not run ({check['error']}), "
                      f"so an extra chorus could still be hiding.")
    else:
        unsheeted = list(check.get("unsheeted") or [])
    blocks = song_sections(lines, total, downbeats, set(flagged), spans)
    name = " ".join(str(title or song_title).split())[:120] or song_title
    folder = config.load().work_dir(who) / "shot_maps" / (slug(name) or "song")
    md_path = next_free(folder, "shot_map", ".md")
    suffix = md_path.stem[len("shot_map"):]
    json_path = folder / f"shots{suffix}.json"
    if json_path.exists():
        raise StudioRefused(f"{json_path.name} already exists, and the studio never overwrites.")
    when = datetime.now().strftime("%a %d %b %Y")
    md_path.write_text(shot_map_markdown(title=name, maker=who, song=audio, total=total,
                                         bars=_bars(downbeats, 0, total + 1), blocks=blocks, flagged=flagged,
                                         unsheeted=unsheeted, when=when, check_note=check_note), encoding="utf-8")
    record = {"title": name, "song": str(audio), "cache": str(cache), "seconds": total, "made_by": who,
              "made_at": datetime.now().isoformat(timespec="seconds"), "flagged": flagged, "unsheeted": unsheeted,
              "sections": [{"name": b["name"], "start": b["start"], "end": b["end"], "seconds": b["seconds"],
                            "bars": b["bars"], "clip": "",
                            "lines": [{"text": l["text"], "start": l["start"],
                                       **({"flagged": True} if l["flagged"] else {}),
                                       **({"guessed": True} if l["guessed"] else {})} for l in b["lines"]]}
                           for b in blocks]}
    json_path.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return {"ok": True, "shot_map": str(md_path), "shots_json": str(json_path), "sections": len(blocks),
            "seconds": total, "flagged": flagged, "unsheeted": unsheeted,
            **({"unsheeted_note": check_note} if unsheeted is None else {}),
            "outline": [f"{b['name']} {clock_tenths(b['start'])}-{clock_tenths(b['end'])} ({b['bars']} bars)"
                        for b in blocks],
            "next_step": "Read the map with the person you are making it with and write the shots in. Then make "
                         "each shot (a rendered HyperFrames project, a camera move on a still, any mp4), put its "
                         "path in that section's clip in shots.json, and call "
                         f"music_video_assemble(song, title, shots='{json_path}')."}


# ── music_video_assemble ───────────────────────────────────────────────────

def mv_project_name(title: str, version: str = "", shape: str = "landscape") -> str:
    """hf-mv-<title>[-version]; another shape adds its name (hf-mv-<title>-vertical[-v2])."""
    base = ("hf-mv-" + (dash_slug(title) or "song"))[:56].rstrip("-")
    shape = hf.check_shape(shape)
    if shape != "landscape":
        base = base[:55 - len(shape)].rstrip("-") + "-" + shape
    return f"{base}-{version}" if version else base


def _load_shots(shots) -> list:
    if isinstance(shots, str):
        p = readable(shots, "shots file")
        if p.suffix.lower() != ".json":
            raise StudioRefused("shots should be a list of {start, clip}, or the path of a shots.json.")
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            raise StudioRefused(f"{p.name} isn't readable JSON.") from None
        rows = data.get("sections") if isinstance(data, dict) else data
        return rows if isinstance(rows, list) else []
    if isinstance(shots, list):
        return shots
    raise StudioRefused("shots should be a list of {start, clip} (or {start, end, clip}), or a shots.json path.")


def plan_shots(shots, total: float) -> tuple[list[dict], list[str]]:
    """Check every shot before anything is copied: readable clip, start/end in the song, no overlap."""
    rows = _load_shots(shots)
    if len(rows) > MAX_SHOTS:
        raise StudioRefused(f"That is {len(rows)} shots; {MAX_SHOTS} is the most one video takes.")
    notes, given = [], []
    for i, s in enumerate(rows):
        if not isinstance(s, dict):
            raise StudioRefused(f"Shot #{i + 1} should be an object like {{start, clip}}.")
        if not str(s.get("clip") or "").strip():
            notes.append(f"shot #{i + 1} ({s.get('name') or 'unnamed'}) has no clip yet, so its span shows the backdrop")
            continue
        try:
            start = float(s.get("start"))
        except (TypeError, ValueError):
            raise StudioRefused(f"Shot #{i + 1} needs a start in seconds.") from None
        if start < 0:
            raise StudioRefused(f"Shot #{i + 1} starts before the song does.")
        if start >= total:
            raise StudioRefused(f"Shot #{i + 1} starts at {clock_tenths(start)}, past the end of the song "
                                f"({clock_tenths(total)}).")
        end = s.get("end")
        if end not in (None, ""):
            try:
                end = float(end)
            except (TypeError, ValueError):
                raise StudioRefused(f"Shot #{i + 1}'s end should be seconds.") from None
            if end <= start:
                raise StudioRefused(f"Shot #{i + 1} ends before it starts.")
            if end > total + 0.05:
                raise StudioRefused(f"Shot #{i + 1} ends at {clock_tenths(end)}, past the end of the song "
                                    f"({clock_tenths(total)}).")
        clip = readable(str(s["clip"]), "clip")
        ext = clip.suffix.lower()
        if ext not in VIDEO_EXT and ext not in STILL_EXT:
            raise StudioRefused(f"Shot #{i + 1}'s clip {clip.name} isn't a video (mp4/mov/webm/mkv) or a still "
                                f"(png/jpg/webp).")
        given.append({"i": i + 1, "name": str(s.get("name") or f"shot {i + 1}")[:60], "start": round(start, 3),
                      "end": None if end in (None, "") else round(float(end), 3), "clip": clip,
                      "kind": "video" if ext in VIDEO_EXT else "still"})
    if not given:
        raise StudioRefused("Not one shot has a clip yet. Put a video or a still in each shot's clip.")
    given.sort(key=lambda g: g["start"])
    for k, g in enumerate(given):
        nxt = given[k + 1]["start"] if k + 1 < len(given) else total
        if g["kind"] == "video":
            length = seconds_of(g["clip"])
            if length <= 0:
                raise StudioRefused(f"I can't read how long shot #{g['i']}'s clip {g['clip'].name} is.")
            if g["end"] is None:
                g["end"] = round(min(g["start"] + length, nxt, total), 3)
            elif g["end"] - g["start"] > length + 0.05:
                notes.append(f"shot #{g['i']} asks for {g['end'] - g['start']:.1f} s but its clip is "
                             f"{length:.1f} s, so it ends early and the backdrop shows")
                g["end"] = round(g["start"] + length, 3)
        elif g["end"] is None:
            g["end"] = round(min(nxt, total), 3)
        g["end"] = round(min(g["end"], total), 3)
    for a, b in zip(given, given[1:]):
        if b["start"] < a["end"] - 0.001:
            raise StudioRefused(f"Shot #{a['i']} ({clock_tenths(a['start'])} to {clock_tenths(a['end'])}) overlaps "
                                f"shot #{b['i']} (from {clock_tenths(b['start'])}). Shots take turns; give one an "
                                f"earlier end.")
    return given, notes


def _gaps(shots: list[dict], total: float) -> list[dict]:
    out, at = [], 0.0
    for s in shots:
        if s["start"] - at > 0.05:
            out.append({"from": round(at, 3), "to": s["start"]})
        at = max(at, s["end"])
    if total - at > 0.05:
        out.append({"from": round(at, 3), "to": round(total, 3)})
    return out


def mv_index_html(*, title: str, credit: str, look: str, song: str, seconds: float, shots: list[dict],
                  lines: list[dict], downbeats: list[float], colors: dict | None = None,
                  shape: str = "landscape", backdrop: str = "", beats: list[float] | None = None,
                  envelope: dict | None = None, figure_layer: dict | None = None, font: bool = False) -> str:
    """The shots on the video track, the lyric backdrop under them for the gaps, the song as the one
    audio track, and the lyric look on top. Each <video> carries its own timing (never inside a timed
    wrapper), is muted and inline; every shot is fitted by a centred cover-crop (never stretched,
    never black bars)."""
    width, height = hf.shape_size(shape)
    deco = hf.backdrop_parts(backdrop, shape=shape, palette=colors or None, seconds=seconds, beats=beats,
                             downbeats=downbeats, envelope=envelope)
    figs = figure_layer or {"css": "", "html": "", "js": []}
    total = round(float(seconds), 3)
    parts, moves = [], []
    for s in shots:
        start, dur = float(s["start"]), float(s["end"]) - float(s["start"])
        if s["kind"] == "video":
            parts.append(f'<video id="{s["id"]}" class="clip shot" src="{hf.esc(s["src"])}" data-start="{start:.3f}" '
                         f'data-duration="{dur:.3f}" data-track-index="1" muted playsinline></video>')
        else:
            parts.append(f'<section id="{s["id"]}" class="clip" data-start="{start:.3f}" data-duration="{dur:.3f}" '
                         f'data-track-index="1"><img id="{s["id"]}-img" class="still" src="{hf.esc(s["src"])}" alt="" />'
                         f'</section>')
            moves.append(f'tl.fromTo("#{s["id"]}-img", {{scale: 1.0}}, {{scale: 1.08, duration: {dur:.3f}, '
                         f'ease: "none"}}, {start:.3f});')
    opening = min(shots[0]["start"] if shots else total, lines[0]["start"] if lines else total)
    lyric_parts, lyric_moves = hf.title_and_lines(title=title, credit=credit, look=look, lines=lines,
                                                  opening=opening if lines else 0.0, total=total, track_base=4)
    moves += lyric_moves
    if look == "kinetic" and lines:
        for d in downbeats:
            if 0 <= float(d) < total - 0.5:
                moves.append(f'tl.fromTo("#stage", {{scale: 1.018}}, {{scale: 1, duration: 0.45, ease: "power2.out"}}, {float(d):.3f});')
    moves.append(f'tl.fromTo("#glow", {{xPercent: -12, yPercent: 8}}, '
                 f'{{xPercent: 14, yPercent: -10, duration: {total:.3f}, ease: "none"}}, 0);')
    moves += deco["js"] + list(figs.get("js") or [])
    style = (hf.base_style(font) + MV_STYLE + hf.palette_css(colors or None) + hf.shape_css(shape)
             + deco["css"] + figs.get("css", ""))
    back = f'<div class="night"></div><div id="glow"></div>{deco["html"]}'
    middle = parts + (['<div id="mvveil"></div>'] if lines else []) + [figs.get("html", "")]
    return hf.page(title=title, width=width, height=height, total=total, style=style, back=back, middle=middle,
                   stage=lyric_parts, song=song, moves=moves,
                   note="Written by the studio (music_video_assemble). Don't edit by hand: to change a shot, "
                        "change shots and assemble again with the next version.")


def music_video_assemble(identity: str, song: str, title: str, shots, lyrics: bool = True, look: str = "pills",
                         made_for: str = "", version: str = "", colors: str = "", credit: str = "",
                         shape: str = "landscape", backdrop: str = "", figures=None, *, _check=None) -> dict:
    from . import palette as pal
    from . import songs
    who = maker_label(identity)
    clean_title = " ".join(str(title or "").split())[:120]
    if not clean_title:
        raise StudioRefused("A music video needs a title, so its versions can find each other.")
    look = hf.check_look(look)
    shape = hf.check_shape(shape)
    backdrop = hf.check_backdrop(backdrop)
    ver = hf.check_version(version)
    if _check is None:
        hf.need_hyperframes()
    audio, song_title = songs.resolve_song(song)
    total = seconds_of(audio)
    if total <= 0:
        raise StudioRefused(f"I can't read how long {audio.name} is.")
    cache = songs.cache_dir(audio, song_title)
    lines: list[dict] = []
    timing: dict = {}
    if (cache / "timing.json").is_file():
        timing = json.loads((cache / "timing.json").read_text(encoding="utf-8"))
    downbeats = timing.get("downbeats", [])
    if backdrop and not timing:
        raise StudioRefused(f"'{song_title}' isn't timed yet, and a backdrop moves on its beats. Run "
                            f"song_prepare(song=...) first, or leave backdrop blank.")
    if lyrics:
        if not (cache / "song.lines.json").is_file():
            raise StudioRefused(f"'{song_title}' isn't timed yet, so its words can't go on screen. Run "
                                f"song_prepare(song=...) first, or pass lyrics=false for a video with no words.")
        lines = songs.lines_for_props(json.loads((cache / "song.lines.json").read_text(encoding="utf-8")), total)
    planned, notes = plan_shots(shots, total)
    wanted_figures = []
    if figures not in (None, "", []):
        from . import figures as fig
        wanted_figures = fig.parse_figures(figures, total, alive_ok=False)
    palette = pal.resolve_colors(colors, audio, who)
    name = mv_project_name(clean_title, ver, shape)
    project = writable(hf.projects_dir() / name)
    if project.exists():
        raise StudioRefused(f"The project {name} already exists, and the studio never overwrites. "
                            f"Give it a version (v2, v3).")
    envelope = None
    if backdrop:
        try:
            envelope = songs.song_envelope(cache, audio, timing)
        except Exception as exc:
            raise StudioRefused(f"I couldn't read the song's loudness for the backdrop ({exc}); "
                                f"leave backdrop blank, or try again.") from None
    try:
        assets = project / "assets"
        assets.mkdir(parents=True)
        song_name = "song" + audio.suffix.lower()
        files = {song_name: audio}
        placed = []
        for n, s in enumerate(planned, 1):
            asset = f"shot_{n:02d}{s['clip'].suffix.lower()}"
            files[asset] = s["clip"]
            placed.append({"id": f"shot-{n}", "kind": s["kind"], "src": f"assets/{asset}", "start": s["start"],
                           "end": s["end"], "name": s["name"], "from": str(s["clip"])})
        for asset, src in files.items():
            shutil.copy2(src, assets / asset)
        font = hf.copy_font(assets)
        (project / "lines.json").write_text(json.dumps(
            {"lines": lines, "look": look, "seconds": total}, ensure_ascii=False, indent=1), encoding="utf-8")
        record = {"title": clean_title, "made_by": who, "made_for": " ".join(str(made_for or "").split())[:40],
                  "version": ver, "song": str(audio), "song_title": song_title, "seconds": total,
                  "lyrics": bool(lyrics), "look": look, "shape": shape, "size": list(hf.shape_size(shape)),
                  "backdrop": backdrop or "none", "colors": palette or "default", "shots": placed,
                  "gaps": _gaps(placed, total), "notes": notes, "made_at": datetime.now().isoformat(timespec="seconds")}
        figs = None
        if wanted_figures:
            opening = min(placed[0]["start"] if placed else total, lines[0]["start"] if lines else total)
            figs = hf.figure_parts(wanted_figures, shape=shape, look=look, lines=lines, seconds=total,
                                   beats=timing.get("beats", []), downbeats=downbeats, assets=assets,
                                   opening=opening, alive=False)
            record["figures"] = [{k: f.get(k) for k in ("figure", "move", "place", "size", "from", "to", "then")}
                                 for f in wanted_figures]
        (project / "shots.json").write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        index = mv_index_html(title=clean_title, credit=" ".join(str(credit or "").split())[:80], look=look,
                              song=f"assets/{song_name}", seconds=total, shots=placed, lines=lines,
                              downbeats=downbeats, colors=palette, shape=shape, backdrop=backdrop,
                              beats=timing.get("beats", []), envelope=envelope, figure_layer=figs, font=font)
        hf.write_project_files(project, index, {})
        check = (_check or hf.hf_check)(project)
    except StudioRefused:
        shutil.rmtree(project, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(project, ignore_errors=True)
        raise StudioRefused(f"The project couldn't be built: {exc}") from None
    if not check.get("ok"):
        shutil.rmtree(project, ignore_errors=True)
        raise StudioRefused(f"HyperFrames check found {check.get('errors')} error(s), so the project was taken "
                            f"down again: {' | '.join(check.get('findings') or [])[:700] or check.get('raw', '')[-500:]}")
    out_name = f"{slug(clean_title)[:60 - len(shape) - 1].rstrip('_')}_{shape}" if shape != "landscape" else ""
    render = (f"film_render_start(project='{name}', title='{out_name or clean_title}'"
              + (f", version='{ver}'" if ver else "") + ")")
    return {"ok": True, "project": name, "folder": str(project), "seconds": total, "shots": len(placed),
            "gaps": record["gaps"], "lyric_lines": len(lines), "colors": palette or "default",
            "shape": shape, "size": record["size"], "backdrop": backdrop or "none",
            "check": {k: check.get(k) for k in ("ok", "errors", "warnings")}, "notes": notes,
            "next_step": f"film_look(what='{name}', at='<a few seconds inside a shot, a gap and a line>') to "
                         f"snapshot it (nothing is rendered yet). When it looks right: {render}. To change a "
                         f"shot, change shots and assemble again with the next version."}


# ── the tools ──────────────────────────────────────────────────────────────

def register(mcp) -> None:
    import asyncio

    from .core_tools import refusing

    @mcp.tool(annotations={"readOnlyHint": False})
    @refusing("No shot map: ")
    async def shot_map(identity: str = "", song: str = "", title: str = "",
                       shots: list[dict] | str | None = None) -> dict:
        """PLAN A MUSIC VIDEO: a timed shot map of a song, one block per section, a row per lyric line.

        Words to reach for: shot map, shot list, plan the music video, storyboard the song, when does the
        chorus start, how long is the verse, how many bars, section times.
        song: a timed song (song_prepare, or lyric_video_start, times it); a path or a few title words.
        title: the video's name (blank = the song's).
        shots: optional [{name, start, end}] spans instead of one block per [Section], or "beat_map":
          one block per beat of the beat map in the song's folder (its words name each block; it refuses
          while two beats overlap, since blocks take turns).
        Writes a plain-markdown map (## SECTION with start, end, seconds and bars; each lyric with its
        time and an empty shot cell; [CHECK] on lines the checker doubts) and shots.json for
        music_video_assemble. The header names every flagged line and any singing with no words on
        the sheet, so nobody plans a shot on a wrong time.
        """
        return await asyncio.to_thread(globals()["shot_map"], identity, song, title, shots)

    @mcp.tool(annotations={"readOnlyHint": False})
    @refusing("Not assembled: ")
    async def music_video_assemble(identity: str = "", song: str = "", title: str = "",
                                   shots: list[dict] | str | None = None, lyrics: bool = True, look: str = "pills",
                                   made_for: str = "", version: str = "", colors: str = "", credit: str = "",
                                   shape: str = "landscape", backdrop: str = "",
                                   figures: list | str | None = None) -> dict:
        """ASSEMBLE A MUSIC VIDEO: your shots and the song become ONE HyperFrames project, words on top.

        Words to reach for: put the shots together, assemble the music video, cut the video to the song,
        lyrics over my clips, vertical music video, square, bars or a pulse in the gaps.
        song: a path from song_find, or a few words of its title.
        shots: [{start, clip}] or [{start, end, clip}] in seconds, or the path of a shots.json from
          shot_map with each section's clip filled in. A clip is a video or a still (a still is shown
          for its span with a gentle push; for a chosen move, make it a clip first with
          video_dress(verb="ken_burns")). Gaps show the backdrop. Shots may not overlap or run past
          the song.
        lyrics: true lays the timed words over the shots (the song must be timed). look: pills|kinetic.
        colors: "" (the default), "cover" (from the song's cover art), or a picture's path.
        shape: "landscape", "square" or "vertical". Every shot is fitted by a centred cover-crop (so frame
          the subject near the middle). Another shape is its own project.
        backdrop: blank, "bars", "wash" or "pulse": moves with the song's beats and loudness in the gaps
          (the song must be timed).
        figures: cut-outs from the figure closet dancing over the shots, as for lyric_video_start (no
          live character here: it would take minutes inside one call).
        Builds the project, checks it with HyperFrames (0 errors or it is taken down) and does NOT
        render. Next: film_look(what=<project>) to snapshot it, then film_render_start(project=...).
        """
        return await asyncio.to_thread(globals()["music_video_assemble"], identity, song, title, shots, lyrics,
                                       look, made_for, version, colors, credit, shape, backdrop, figures)
