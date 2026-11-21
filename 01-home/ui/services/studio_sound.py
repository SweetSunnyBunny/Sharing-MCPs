"""Studio sound: a script into pages or a table read, and voice takes into one mixed audio drama."""

# ANAM GUIDE: STUDIO SOUND (the script-and-sound half of the studio, without a shell)
# What: three tools, registered from register(mcp) at the bottom (scripts/anam_context_mcp.py
#   calls it, so this file and studio_picture.py never have to edit that file at the same time):
#   script_make  a Fountain script -> a screenplay PDF or HTML (screenplain), or -> its dialogue
#                as parts shaped exactly like elevenlabs.text_to_dialogue's arguments.
#   drama_mix    voice takes (+ an optional bed) -> one levelled, mastered file. ffmpeg only.
#   voice_trim   one take with its head, tail and long pauses trimmed. ffmpeg only.
# Why: scripts and audio drama mixing should need as little shell as possible.
# Engine choice: ffmpeg alone, nothing installed. pedalboard (rooms, compressor, limiter) and
#   auto-editor (silence trims) were considered; ffmpeg already on PATH does
#   all of it: concat with gaps, silenceremove, sidechaincompress ducking, acompressor, a
#   measured two-pass master with alimiter, and a room as a real convolution (afir) against an
#   impulse response that ffmpeg itself synthesises (decaying noise, aevalsrc). No IR files.
# Silence trim semantics, measured on this ffmpeg (2025-11 build): silenceremove keeps
#   stop_duration + stop_silence of a long pause, so a pause capped at P uses
#   stop_duration=P, stop_silence=0.
# Tiers: a mix whose takes and gaps add up to SYNC_LIMIT_S or less runs while you wait;
#   longer goes to the studio's job runner (python -m services.studio_hands <job id>, kind
#   "command", one step: python -m services.studio_sound mix <plan.json>) and wakes the maker.
# Laws (the studio's, kept here): the maker is stamped, never typed · paths are resolved, then
#   checked against the studio's read roots · nothing is ever overwritten · this spends nothing:
#   no ElevenLabs, no network.
# Tests: tests/test_studio_sound.py.

from __future__ import annotations

import importlib.util
import io
import json
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from services import film_door
from services import studio_hands as hands
from services.studio_hands import StudioRefused

# ── scripts ────────────────────────────────────────────────────────────────

SCRIPT_EXT = {".fountain", ".txt", ".md"}
SCRIPT_TO = ("pdf", "html", "lines")
SCRIPT_TEXT_MAX = 500_000
# The limits of elevenlabs · text_to_dialogue, as the ElevenLabs worker sets them in its src/index.ts
# (MAX_DIALOGUE_CHARS / MAX_DIALOGUE_VOICES / MAX_DIALOGUE_LINES, from ElevenLabs' docs).
DIALOGUE_MAX_CHARS = 2000
DIALOGUE_MAX_VOICES = 10
DIALOGUE_MAX_LINES = 60
_VOICE_NAME = re.compile(r"[A-Za-z0-9_-]{2,40}")
# What text_to_dialogue's `voice` accepts, as the worker itself defines it
# (elevenlabs-worker/src/index.ts, VOICES and resolveVoice): one of these names, any case, or a
# raw ElevenLabs voice_id (16 or more letters and digits). Nothing else: a library voice's display
# name is refused there ("Unknown voice"), so pass its voice_id instead. Keep this list in step
# with your own worker's VOICES.
WORKER_VOICES = ("atlas", "avery", "claude", "ember", "juniper", "river", "rowan", "sage")
CAST_VALUES = ("a cast value is one of the worker's voice names (" + ", ".join(WORKER_VOICES)
               + "; case doesn't matter) or a raw ElevenLabs voice_id (16 or more letters and digits). "
               "Any other name, a library voice's display name included, is refused by the worker: "
               "give its voice_id instead.")

# ── mixing ─────────────────────────────────────────────────────────────────

MIX_RATE = 48000
DEFAULT_GAP_S = 0.35
DEFAULT_LUFS = -16.0             # spoken audio usually sits near -16; music is often mastered louder
LIMIT_DB = -2.0                  # sample-peak ceiling; keeps the measured true peak at or under -1 dBFS
VOX_LEVEL_LUFS = -20.0           # the voices are set here before the bed and the bus, so ducking is predictable
DEFAULT_BED_DB = -15.0           # the bed's loudness under the voices' before ducking, in LU
MAX_PAUSE_S = 0.6
TRIM_THRESHOLD_DB = -50
ROOMS = {                         # (reverb time s, pre-delay s, wet level, IR low-pass Hz)
    "none": None,
    "small": (0.35, 0.006, 0.16, 7000),
    "hall": (1.6, 0.022, 0.24, 5000),
}
# Sidechain (threshold, ratio). With the voices set to -20 LUFS these measured 6.0, 8.6 and 12.6 dB
# under a line (bed alone, RMS while a take speaks vs. in a 3 s gap).
DUCKS = {"light": (0.02, 2.0), "normal": (0.01, 3.0), "deep": (0.004, 6.0)}
FORMATS = {"mp3": ["-ar", "44100", "-c:a", "libmp3lame", "-b:a", "192k"],
           "wav": ["-ar", "48000", "-c:a", "pcm_s16le"]}
MAX_TAKES = 300
# Takes + gaps up to four minutes mix while you wait; longer is a job. Measured: 197 s of takes with a
# looped bed and a hall took 12.6 s, so four minutes is about 16 s, well inside a tool call.
SYNC_LIMIT_S = 240.0
MIX_LIMIT_S = 3600
OPTION_KEYS = {"lufs", "bed_db", "room", "duck", "trim", "max_pause_s", "lead_in_s", "tail_s",
               "fade_in_s", "fade_out_s", "loop_bed", "format"}


# ── small pieces ───────────────────────────────────────────────────────────

def _slug(text: str, fallback: str) -> str:
    return film_door._slug(text) or fallback


def _number(value, what: str, lo: float, hi: float, default: float) -> float:
    if value is None or value == "":
        return default
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise StudioRefused(f"{what} should be a number, not '{value}'.") from None
    if not lo <= n <= hi:
        raise StudioRefused(f"{what} should be between {lo:g} and {hi:g}, not {n:g}.")
    return n


def _receipt(out: Path, made_by: str, made_for: str, kind: str, made_from: list[str], **extra) -> Path:
    """The four tags of the studio map (made_by, made_for, kind, draft), beside the thing, as plain JSON. Not the ledger."""
    note = out.with_name(out.name + ".made.json")
    note.write_text(json.dumps({"made_by": made_by, "made_for": str(made_for or "").strip()[:40],
                                "kind": kind, "draft": True, "made_from": made_from,
                                "made_at": datetime.now().isoformat(timespec="seconds"), **extra},
                               indent=2, ensure_ascii=False), encoding="utf-8")
    return note


def _ffmpeg(cmd: list[str], timeout: int = 900) -> None:
    proc = hands._run(cmd, timeout=timeout)
    if proc.returncode != 0:
        raise StudioRefused(f"ffmpeg stopped: {(proc.stderr or '').strip()[-500:] or 'no message'}")


def _need_ffmpeg() -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise StudioRefused("ffmpeg isn't on this machine's PATH, so nothing can be mixed here.")


# ── script_make: Fountain -> pages, or -> a table read ─────────────────────

_EXTENSION = re.compile(r"\s*\([^)]*\)")


def character_name(raw: str) -> str:
    """'CLAUDE (V.O.)' -> 'CLAUDE', '@McGregor' -> 'McGregor', 'ROWAN ^' -> 'ROWAN'."""
    name = str(raw or "").strip().lstrip("@").rstrip("^").strip()
    return _EXTENSION.sub("", name).strip() or name


def fountain_lines(body: str) -> dict:
    """The spoken lines of a Fountain script, in order. Parentheticals are kept beside the
    line they direct and are never spoken; action, headings and transitions are not dialogue."""
    if importlib.util.find_spec("screenplain") is None:
        raise StudioRefused("screenplain isn't installed in this python, so scripts can't be read here.")
    from screenplain import types
    from screenplain.parsers import fountain

    play = fountain.parse(io.StringIO(str(body or "").lstrip("\ufeff")))
    lines: list[dict] = []
    scene = 0
    heading = ""

    def take(dialog) -> None:
        who = character_name(str(dialog.character))
        said: list[str] = []
        direction = ""

        def close() -> None:
            nonlocal said, direction
            text = " ".join(" ".join(said).split())
            if text:
                lines.append({"character": who, "text": text, "parenthetical": direction,
                              "scene": scene, "heading": heading})
                direction = ""
            said = []

        for is_paren, piece in dialog.blocks:
            piece = str(piece).strip()
            if is_paren:
                close()
                direction = (direction + " " + piece).strip() if direction else piece
            elif piece:
                said.append(piece)
        close()

    for p in play:
        if isinstance(p, types.Slug):
            scene += 1
            heading = str(p.line).strip()
        elif isinstance(p, types.Dialog):
            take(p)
        elif isinstance(p, types.DualDialog):
            take(p.left)
            take(p.right)
    characters: list[str] = []
    for line in lines:
        if line["character"].upper() not in {c.upper() for c in characters}:
            characters.append(line["character"])
    title = " ".join(play.title_page.get("Title", [])).strip() if play.title_page else ""
    return {"title": title, "lines": lines, "characters": characters}


def _pieces(text: str, limit: int) -> list[str]:
    """A line too long for one call, cut at sentence ends (or at a space, if it must)."""
    if len(text) <= limit:
        return [text]
    out, cur = [], ""
    for sentence in re.split(r"(?<=[.!?\u2026])\s+", text):
        while len(sentence) > limit:
            cut = sentence.rfind(" ", 0, limit)
            if cut <= 0:
                cut = limit
            if cur:
                out.append(cur)
                cur = ""
            out.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if cur and len(cur) + 1 + len(sentence) > limit:
            out.append(cur)
            cur = sentence
        else:
            cur = f"{cur} {sentence}".strip()
    if cur:
        out.append(cur)
    return [p for p in out if p]


def dialogue_parts(lines: list[dict], cast: dict | None = None, *, max_chars: int = DIALOGUE_MAX_CHARS,
                   max_voices: int = DIALOGUE_MAX_VOICES, max_lines: int = DIALOGUE_MAX_LINES) -> dict:
    """Split the spoken lines into calls that each fit text_to_dialogue's limits.

    Each part's `call` is exactly the tool's arguments: {"lines": [{"voice", "text"}]}. A part
    is broken at a scene change when the whole next scene would not fit in what is left of it.
    Distinct characters are counted against the voice limit (two characters may share a voice,
    never the other way round), so a part never needs more than max_voices voices.
    """
    voices = {str(k).strip().upper(): str(v).strip() for k, v in (cast or {}).items()}
    rows = []
    for i, line in enumerate(lines):
        for piece in _pieces(" ".join(str(line["text"]).split()), max_chars):
            rows.append({**line, "text": piece, "index": i})
    parts: list[dict] = []
    cur: list[dict] = []

    def size(chunk):
        return sum(len(r["text"]) for r in chunk), {r["character"].upper() for r in chunk}

    def fits(chunk):
        chars, who = size(chunk)
        return chars <= max_chars and len(who) <= max_voices and len(chunk) <= max_lines

    def flush():
        nonlocal cur
        if cur:
            chars, _who = size(cur)
            names = []
            for r in cur:
                if r["character"] not in names:
                    names.append(r["character"])
            parts.append({"part": len(parts) + 1, "chars": chars, "characters": names,
                          "call": {"lines": [{"voice": voices.get(r["character"].upper(), ""), "text": r["text"]}
                                             for r in cur]}})
            for r in cur:
                r["part"] = len(parts)
        cur = []

    for n, row in enumerate(rows):
        if cur and row["scene"] != cur[-1]["scene"]:
            scene_rows = [r for r in rows[n:] if r["scene"] == row["scene"]]
            if not fits(cur + scene_rows) and fits(scene_rows):
                flush()
        if not fits(cur + [row]):
            flush()
        cur.append(row)
    flush()
    script = [{"character": r["character"], "text": r["text"], "parenthetical": r["parenthetical"],
               "scene": r["scene"], "part": r["part"]} for r in rows]
    everyone = []
    for r in rows:
        if r["character"] not in everyone:
            everyone.append(r["character"])
    needs = [c for c in everyone if not voices.get(c.upper())]
    return {"parts": parts, "script": script, "characters": everyone, "needs_voice": needs}


def _script_body(source: str, text: str) -> tuple[str, Path | None]:
    has_source, has_text = bool(str(source or "").strip()), bool(str(text or "").strip())
    if has_source and has_text:
        raise StudioRefused("Give the script ONE way: source (a file) or text (the Fountain itself), not both.")
    if not has_source and not has_text:
        raise StudioRefused("Give the script: source (a .fountain, .txt or .md file) or text (the Fountain itself).")
    if has_text:
        if len(text) > SCRIPT_TEXT_MAX:
            raise StudioRefused(f"That script is {len(text):,} characters; pass it as a file instead.")
        return str(text), None
    p = hands._readable(source, "script")
    if p.suffix.lower() not in SCRIPT_EXT:
        raise StudioRefused(f"{p.name} isn't a script file; a script is .fountain, .txt or .md.")
    return p.read_text(encoding="utf-8-sig", errors="replace"), p


def _cast(cast) -> dict:
    if not cast:
        return {}
    if not isinstance(cast, dict):
        raise StudioRefused("cast maps each character to a voice, like {\"MAYA\": \"river\"}.")
    for who, voice in cast.items():
        if not _VOICE_NAME.fullmatch(str(voice or "").strip()):
            raise StudioRefused(f"The voice for {who} should be a pack voice name or an ElevenLabs voice_id, "
                                f"not '{voice}'.")
    return cast


def _pdf_pages(path: Path):
    try:
        import fitz  # PyMuPDF, when it is installed
        with fitz.open(path) as doc:
            return doc.page_count
    except Exception:
        try:
            return len(re.findall(rb"/Type\s*/Page(?!s)", path.read_bytes())) or None
        except OSError:
            return None


def script_make(identity: str, source: str = "", text: str = "", name: str = "", to: str = "pdf",
                made_for: str = "", cast: dict | None = None) -> dict:
    maker = hands._stamp(identity)
    to = str(to or "pdf").strip().lower()
    if to not in SCRIPT_TO:
        raise StudioRefused(f"to should be pdf, html or lines, not '{to}'.")
    body, src = _script_body(source, text)
    cast = _cast(cast)
    read = fountain_lines(body)
    if to == "lines":
        if not read["lines"]:
            raise StudioRefused("I found no dialogue in that script: a line is a CHARACTER NAME in capitals on "
                                "its own line, with what they say on the lines under it.")
        split = dialogue_parts(read["lines"], cast)
        parts = split["parts"]
        out = {"ok": True, "title": read["title"], "spoken_lines": len(split["script"]), "parts": parts,
               "characters": split["characters"], "needs_voice": split["needs_voice"],
               "script": split["script"], "spent": "nothing", "cast_values": CAST_VALUES,
               "limits": {"chars_per_call": DIALOGUE_MAX_CHARS, "voices_per_call": DIALOGUE_MAX_VOICES,
                          "lines_per_call": DIALOGUE_MAX_LINES}}
        if split["needs_voice"]:
            out["next_step"] = ("Choose a voice for " + ", ".join(split["needs_voice"]) + " (list_voices names "
                                "them), then call this again with cast={CHARACTER: voice}. Parentheticals are in "
                                "script, never spoken: turn one into a [tag] in the text if you want it heard.")
        else:
            out["next_step"] = (f"{len(parts)} call(s) to elevenlabs · text_to_dialogue, each with arguments=parts[n].call "
                                "(this costs credits, so check the script reads well aloud first). Each answer is a link "
                                "that expires in 7 days: save each file with media_save(url, name), then "
                                "drama_mix(voices=[the saved paths, in order]) joins and levels them.")
        return out
    if importlib.util.find_spec("screenplain") is None:
        raise StudioRefused("screenplain isn't installed in this python, so no pages can be made here.")
    slug = _slug(name or (src.stem if src else read["title"]), "script")
    folder = hands._work_dir(maker) / "scripts" / slug
    out = hands._unused(folder / f"{slug}.{to}")
    fountain_file = src
    if src is None:
        fountain_file = folder / f"{slug}.fountain"
        if fountain_file.exists():
            if fountain_file.read_text(encoding="utf-8-sig", errors="replace") != body:
                raise StudioRefused(f"{fountain_file.name} already holds a different script, and the studio never "
                                    f"overwrites. Give it a new name.")
        else:
            fountain_file.write_text(body, encoding="utf-8")
    cmd = [sys.executable, "-X", "utf8", "-m", "screenplain.main", "--format", to, "--encoding", "utf-8-sig",
           str(fountain_file), str(out)]
    proc = hands._run(cmd, timeout=300, cwd=str(hands.ROOT))
    if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
        out.unlink(missing_ok=True)
        raise StudioRefused(f"screenplain stopped: {(proc.stderr or proc.stdout or '').strip()[-400:] or 'nothing came out'}")
    pages = _pdf_pages(out) if to == "pdf" else None
    _receipt(out, maker, made_for, f"script {to}", [str(fountain_file)])
    return {"ok": True, "path": str(out), "fountain": str(fountain_file), "pages": pages,
            "title": read["title"], "characters": read["characters"], "spoken_lines": len(read["lines"]),
            "next_step": (f"Look at it before it goes to anyone (Read the {to.upper()}). For a table read, "
                          f"script_make(source='{fountain_file}', to='lines') gives the dialogue in "
                          "text_to_dialogue parts. It spends nothing.")}


# ── drama_mix: voice takes + a bed -> one mastered file ────────────────────

def trim_chain(max_pause_s: float = MAX_PAUSE_S, threshold_db: int = TRIM_THRESHOLD_DB) -> str:
    """Head silence to 0.05 s, every pause longer than max_pause_s cut to max_pause_s, tail to 0.1 s."""
    th = f"{threshold_db}dB"
    return (f"silenceremove=start_periods=1:start_threshold={th}:start_silence=0.05:"
            f"stop_periods=-1:stop_duration={max_pause_s:g}:stop_threshold={th}:stop_silence=0:detection=rms,"
            f"areverse,silenceremove=start_periods=1:start_threshold={th}:start_silence=0.1:detection=rms,areverse")


def _room_graph(src: str, dst: str, room: str) -> str:
    """A room as a real convolution against an impulse response ffmpeg makes itself: decaying noise."""
    rt, pre, wet, lp = ROOMS[room]
    k = 6.9 / rt                                  # amplitude down 60 dB at the reverb time
    side = "if(lt(t,{p}),0,(2*random({s})-1)*exp(-(t-{p})*{k:.3f}))"
    ir = "|".join(side.format(p=pre, s=s, k=k) for s in (0, 1))
    return (f"[{src}]asplit=2[{dst}_dry][{dst}_send];"
            f"aevalsrc='{ir}':d={rt + pre:.3f}:s={MIX_RATE},lowpass=f={lp},aformat=channel_layouts=stereo[{dst}_ir];"
            f"[{dst}_send][{dst}_ir]afir=gtype=none:irnorm=2[{dst}_wet];"
            f"[{dst}_dry][{dst}_wet]amix=inputs=2:weights=1 {wet}:normalize=0:duration=first[{dst}]")


def voices_command(takes: list[dict], options: dict, out: Path) -> list[str]:
    """Pass 1: every take in order, each after its gap, trimmed and gained, in one room. No -y."""
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error"]
    for t in takes:
        cmd += ["-i", t["path"]]
    graph = []
    for i, t in enumerate(takes):
        chain = [f"aformat=sample_fmts=fltp:sample_rates={MIX_RATE}:channel_layouts=stereo"]
        if t.get("trim"):
            chain.append(trim_chain(options["max_pause_s"]))
        if t.get("gain_db"):
            chain.append(f"volume={t['gain_db']:g}dB")
        if t["gap_s"] > 0:
            chain.append(f"adelay=delays={round(t['gap_s'] * 1000)}:all=1")
        graph.append(f"[{i}:a]{','.join(chain)}[t{i}]")
    joined = "".join(f"[t{i}]" for i in range(len(takes)))
    graph.append(f"{joined}concat=n={len(takes)}:v=0:a=1,apad=pad_dur={options['tail_s']:g}[vox]")
    last = "vox"
    if options["room"] != "none":
        graph.append(_room_graph("vox", "roomed", options["room"]))
        last = "roomed"
    return cmd + ["-filter_complex", ";".join(graph), "-map", f"[{last}]", "-c:a", "pcm_f32le", str(out)]


def premaster_command(vox: Path, vox_lufs: float, seconds: float, options: dict, out: Path,
                      bed: str = "", bed_lufs: float | None = None, *, voices_in_mix: bool = True) -> list[str]:
    """Pass 2: the voices set to VOX_LEVEL_LUFS, the bed under them (looped or cut to length,
    faded, levelled, ducked by the voices through sidechaincompress), then a gentle bus compressor.
    voices_in_mix=False keeps the voices as the sidechain only: the ducked bed alone, for checking."""
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-i", str(vox)]
    vox_gain = VOX_LEVEL_LUFS - vox_lufs
    bus = "acompressor=threshold=0.1:ratio=2:attack=15:release=250:makeup=1"
    if not bed:
        graph = f"[0:a]volume={vox_gain:.2f}dB,{bus}[m]"
    else:
        if options["loop_bed"]:
            cmd += ["-stream_loop", "-1"]
        cmd += ["-i", bed]
        bed_gain = VOX_LEVEL_LUFS + options["bed_db"] - (bed_lufs if bed_lufs is not None else -23.0)
        fade_out = min(options["fade_out_s"], seconds / 2)
        bed_chain = (f"[1:a]aformat=sample_fmts=fltp:sample_rates={MIX_RATE}:channel_layouts=stereo,"
                     f"atrim=0:{seconds:.3f},asetpts=N/SR/TB,volume={bed_gain:.2f}dB,"
                     f"afade=t=in:d={min(options['fade_in_s'], seconds / 2):g},"
                     f"afade=t=out:st={max(0.0, seconds - fade_out):.3f}:d={fade_out:g}[bed]")
        duck = (f"[bed][sc]sidechaincompress=threshold={DUCKS[options['duck']][0]}:ratio={DUCKS[options['duck']][1]}:"
                f"attack=20:release=600:makeup=1[ducked]")
        if voices_in_mix:
            graph = (f"[0:a]volume={vox_gain:.2f}dB,asplit=2[v][sc];{bed_chain};{duck};"
                     f"[v][ducked]amix=inputs=2:duration=first:normalize=0,{bus}[m]")
        else:
            graph = f"[0:a]volume={vox_gain:.2f}dB[sc];{bed_chain};{duck};[ducked]anull[m]"
    return cmd + ["-filter_complex", graph, "-map", "[m]", "-t", f"{seconds:.3f}", "-c:a", "pcm_f32le", str(out)]


def _measure(path: Path) -> dict:
    """ffmpeg's loudnorm measuring pass: integrated loudness and true peak of the whole file."""
    proc = hands._run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
                       "loudnorm=print_format=json", "-f", "null", "-"], timeout=900)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr or "", re.S)
    if not m:
        raise StudioRefused(f"ffmpeg couldn't measure {path.name}: is there any sound in it?")
    data = json.loads(m.group(0))
    i = float(data["input_i"])
    if i < -70:
        raise StudioRefused(f"{path.name} is silent (or nearly), so there is nothing to level.")
    return {"lufs": i, "true_peak_db": float(data["input_tp"])}


def master_command(premaster: Path, measured_lufs: float, options: dict, out: Path) -> list[str]:
    """Pass 3: one linear gain to the target loudness, then a peak limiter. No -y."""
    gain = options["lufs"] - measured_lufs
    limit = round(10 ** (LIMIT_DB / 20), 4)
    chain = f"volume={gain:.2f}dB,alimiter=limit={limit}:attack=5:release=60:level=0"
    return (["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-i", str(premaster), "-af", chain]
            + FORMATS[options["format"]] + [str(out)])


def mix_options(options: dict | None, has_bed: bool) -> dict:
    options = dict(options or {})
    unknown = sorted(set(options) - OPTION_KEYS)
    if unknown:
        raise StudioRefused(f"drama_mix doesn't know the option(s) {', '.join(unknown)}. "
                            f"It takes: {', '.join(sorted(OPTION_KEYS))}.")
    room = str(options.get("room") or "none").strip().lower()
    if room not in ROOMS:
        raise StudioRefused("room should be none, small or hall.")
    duck = str(options.get("duck") or "normal").strip().lower()
    if duck not in DUCKS:
        raise StudioRefused("duck should be light, normal or deep.")
    fmt = str(options.get("format") or "mp3").strip().lower().lstrip(".")
    if fmt not in FORMATS:
        raise StudioRefused("format should be mp3 or wav.")
    room_tail = ROOMS[room][0] + 0.2 if ROOMS[room] else 0.5      # let a room ring out
    tail = _number(options.get("tail_s"), "tail_s", 0, 15, max(2.5 if has_bed else 0.5, room_tail))
    return {"lufs": _number(options.get("lufs"), "lufs", -24, -10, DEFAULT_LUFS),
            "bed_db": _number(options.get("bed_db"), "bed_db", -40, 0, DEFAULT_BED_DB),
            "room": room, "duck": duck, "format": fmt, "trim": bool(options.get("trim", False)),
            "max_pause_s": _number(options.get("max_pause_s"), "max_pause_s", 0.1, 5, MAX_PAUSE_S),
            "lead_in_s": _number(options.get("lead_in_s"), "lead_in_s", 0, 15, 1.5 if has_bed else 0.2),
            "tail_s": tail,
            "fade_in_s": _number(options.get("fade_in_s"), "fade_in_s", 0, 15, 1.0),
            "fade_out_s": _number(options.get("fade_out_s"), "fade_out_s", 0, 15, tail if has_bed else 0),
            "loop_bed": bool(options.get("loop_bed", True))}


def _takes(voices, options: dict) -> list[dict]:
    if isinstance(voices, (str, dict)):
        voices = [voices]
    if not voices:
        raise StudioRefused("Name the voice takes in voices, in the order they are heard.")
    if len(voices) > MAX_TAKES:
        raise StudioRefused(f"That's {len(voices)} takes; one mix takes up to {MAX_TAKES}. Mix it in parts.")
    takes = []
    for n, v in enumerate(voices):
        item = {"path": v} if isinstance(v, str) else dict(v or {}) if isinstance(v, dict) else None
        if item is None or not str(item.get("path") or "").strip():
            raise StudioRefused(f"Take {n + 1} needs a path (a string, or {{path, gap_s, gain_db, trim}}).")
        extra = sorted(set(item) - {"path", "gap_s", "gain_db", "trim"})
        if extra:
            raise StudioRefused(f"Take {n + 1} has {', '.join(extra)}; a take knows path, gap_s, gain_db and trim.")
        p = hands._readable(item["path"], f"take {n + 1}")
        if p.suffix.lower() not in hands.AUDIO_EXT:
            raise StudioRefused(f"{p.name} isn't an audio file (mp3, wav, m4a, flac or ogg).")
        default_gap = options["lead_in_s"] if n == 0 else DEFAULT_GAP_S
        takes.append({"path": str(p),
                      "gap_s": _number(item.get("gap_s"), f"take {n + 1} gap_s", 0, 30, default_gap),
                      "gain_db": _number(item.get("gain_db"), f"take {n + 1} gain_db", -24, 12, 0.0),
                      "trim": bool(item.get("trim", options["trim"]))})
    return takes


def mix_plan(identity: str, voices, bed: str = "", name: str = "", options: dict | None = None,
             made_for: str = "") -> dict:
    """Check a mix request and decide where it lands and which tier runs it. Writes nothing
    but the empty output folder."""
    maker = hands._stamp(identity)
    has_bed = bool(str(bed or "").strip())
    opts = mix_options(options, has_bed)
    takes = _takes(voices, opts)
    bed_path = ""
    if has_bed:
        b = hands._readable(bed, "bed")
        if b.suffix.lower() not in hands.AUDIO_EXT:
            raise StudioRefused(f"{b.name} isn't an audio file, so it can't be a bed.")
        bed_path = str(b)
    _need_ffmpeg()
    seconds = []
    for t in takes:
        s = hands._seconds(Path(t["path"]))
        if s <= 0:
            raise StudioRefused(f"ffprobe couldn't read how long {Path(t['path']).name} is.")
        seconds.append(s)
    total = round(sum(seconds) + sum(t["gap_s"] for t in takes) + opts["tail_s"], 2)
    slug = _slug(name or (Path(takes[0]["path"]).stem + "_mix"), "drama")
    out = hands._work_dir(maker) / "drama" / slug / f"{slug}.{opts['format']}"
    if out.exists():
        raise StudioRefused(f"{out.name} already exists, and the studio never overwrites. Give it a new name.")
    return {"made_by": maker, "made_for": str(made_for or "").strip()[:40], "takes": takes, "bed": bed_path,
            "options": opts, "out": str(out), "input_seconds": total,
            "tier": "now" if total <= SYNC_LIMIT_S else "job"}


def mix_render(plan: dict) -> dict:
    """The three passes, start to finish. Used by both tiers. Leaves only the mix and its receipt."""
    opts = plan["options"]
    out = hands._unused(Path(plan["out"]))
    tmp = out.parent / f".mixing-{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
    tmp.mkdir(parents=True)
    started = time.monotonic()
    try:
        vox = tmp / "voices.wav"
        _ffmpeg(voices_command(plan["takes"], opts, vox), timeout=MIX_LIMIT_S)
        seconds = hands._seconds(vox)
        vox_lufs = _measure(vox)["lufs"]
        bed_lufs = _measure(Path(plan["bed"]))["lufs"] if plan.get("bed") else None
        pre = tmp / "premaster.wav"
        _ffmpeg(premaster_command(vox, vox_lufs, seconds, opts, pre, plan.get("bed", ""), bed_lufs),
                timeout=MIX_LIMIT_S)
        _ffmpeg(master_command(pre, _measure(pre)["lufs"], opts, out), timeout=MIX_LIMIT_S)
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    level = hands._loudness(out)
    result = {"ok": True, "path": str(out), "seconds": hands._seconds(out), "lufs": level.get("lufs"),
              "true_peak_db": level.get("true_peak_db"), "loudness_range": level.get("loudness_range"),
              "target_lufs": opts["lufs"], "took_s": round(time.monotonic() - started, 1),
              "takes": len(plan["takes"]), "bed": plan.get("bed", ""), "room": opts["room"], "duck": opts["duck"]}
    _receipt(out, plan["made_by"], plan.get("made_for", ""), "audio drama mix",
             [t["path"] for t in plan["takes"]] + ([plan["bed"]] if plan.get("bed") else []),
             **{k: result[k] for k in ("seconds", "lufs", "true_peak_db", "room", "duck")})
    result["next_step"] = HEAR_AND_HAND
    return result


HEAR_AND_HAND = ("Listen to it yourself first. media_info(path, loudness=true) is free and gives length, "
                 "LUFS and true peak; music_hear(path) or audio_review(path), where connected, describe the "
                 "sound (music_hear is paid from the OpenRouter balance, by the minute; repeat listens to "
                 "one file are cached). When it is ready, studio_publish(path, caption, to='dm') sends it "
                 "as an mp3 link; remember=true also needs transcript=, the script's words. Keep the script "
                 "next to the finished file so the words are not lost.")


def drama_mix(identity: str, voices, bed: str = "", name: str = "", options: dict | None = None,
              made_for: str = "", *, _spawn=None) -> dict:
    plan = mix_plan(identity, voices, bed, name, options, made_for)
    if plan["tier"] == "now":
        return mix_render(plan)
    job_id, stamp = film_door._new_job_id(plan["made_by"])
    job_dir = film_door.JOBS / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    plan_file = job_dir / "mix_plan.json"
    plan_file.write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    job = {"job_id": job_id, "kind": "command", "made_by": plan["made_by"], "title": f"mix {Path(plan['out']).stem}",
           "label": "drama mix", "made_for": plan["made_for"], "heavy": False, "status": "queued",
           "steps": [{"cmd": [sys.executable, "-X", "utf8", "-m", "services.studio_sound", "mix", str(plan_file)],
                      "cwd": str(hands.ROOT)}],
           "out": plan["out"], "created_at": stamp.isoformat(timespec="seconds"), "limit_s": MIX_LIMIT_S,
           "input_seconds": plan["input_seconds"],
           "note": (f"{plan['input_seconds']:.0f} s of takes is longer than the {SYNC_LIMIT_S:.0f} s mixed while you "
                    f"wait, so it runs as a job and wakes you when done. The loudness it reached is in "
                    f"{Path(plan['out']).name}.made.json beside it. " + HEAR_AND_HAND)}
    return film_door._hand_off(job, _spawn or hands._spawn_runner)


# ── voice_trim: one take, tightened ────────────────────────────────────────

def voice_trim(identity: str, path: str, max_pause_s: float = MAX_PAUSE_S, name: str = "") -> dict:
    maker = hands._stamp(identity)
    src = hands._readable(path, "take")
    if src.suffix.lower() not in hands.AUDIO_EXT:
        raise StudioRefused(f"{src.name} isn't an audio file (mp3, wav, m4a, flac or ogg).")
    pause = _number(max_pause_s, "max_pause_s", 0.1, 5, MAX_PAUSE_S)
    _need_ffmpeg()
    ext = src.suffix.lower() if src.suffix.lower() in (".wav", ".flac") else ".mp3"
    codec = {".wav": ["-c:a", "pcm_s16le"], ".flac": ["-c:a", "flac"], ".mp3": ["-c:a", "libmp3lame", "-b:a", "192k"]}
    slug = _slug(name or (src.stem + "_trimmed"), "take")
    out = hands._unused(hands._work_dir(maker) / "voice" / f"{slug}{ext}")
    before = hands._seconds(src)
    try:
        _ffmpeg(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-i", str(src), "-vn",
                 "-af", trim_chain(pause)] + codec[ext] + [str(out)], timeout=600)
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    after = hands._seconds(out)
    return {"ok": True, "path": str(out), "seconds_before": before, "seconds_after": after,
            "cut_s": round(before - after, 3), "max_pause_s": pause,
            "next_step": "Hear it: music_hear(path) (a few cents of the OpenRouter balance; "
                         "media_info(path) is free). The original is untouched. drama_mix can do this per take "
                         "itself (options {trim: true} or a take's own trim: true)."}


# ── the tools ──────────────────────────────────────────────────────────────

def register(mcp) -> None:
    """Called by scripts/anam_context_mcp.py. Each tool takes identity first (the gateway fills it)."""

    async def _hand(fn, *args, refused: str, **kwargs):
        import asyncio
        try:
            return await asyncio.to_thread(lambda: fn(*args, **kwargs))
        except StudioRefused as exc:
            raise ValueError(f"{refused}: {exc}") from None

    @mcp.tool(annotations={"readOnlyHint": False})
    async def script_make(identity: str, source: str = "", text: str = "", name: str = "", to: str = "pdf",
                          made_for: str = "", cast: dict | None = None) -> dict:
        """MAKE A SCRIPT: a Fountain screenplay into a formatted PDF or HTML, or into a table read's dialogue.

        Words we reach for: screenplay formatting, fountain to pdf, print the script, script pages,
        split a script into voices, table read, cast the characters, dialogue for text_to_dialogue.
        source: a .fountain / .txt / .md file. OR text: the Fountain itself (kept as <name>.fountain).
        to="pdf" or "html": real screenplay pages (screenplain) in your studio work folder, never overwritten.
        to="lines": every spoken line in order, split into parts that each fit ONE call to
          elevenlabs · text_to_dialogue (2,000 characters, 10 voices, 60 lines): each part's `call` is that
          tool's arguments exactly. Parentheticals are kept beside their line and never spoken. It picks no
          voices: cast={"MAYA": "river"} fills them in, and needs_voice says who still has none.
        cast: CHARACTER -> voice. A voice is one of the worker's names (atlas, avery, claude, ember,
          juniper, river, rowan, sage; any case) or a raw ElevenLabs voice_id (16+ letters
          and digits). Any other name is refused by
          text_to_dialogue, a library voice's display name included: give its voice_id instead.
          This spends nothing and writes nothing. Each text_to_dialogue answer is a link that expires in
          7 days: save the file with media_save(url, name), then drama_mix.
        """
        return await _hand(globals()["script_make"], identity, source, text, name, to, made_for, cast,
                           refused="Not made")

    @mcp.tool(annotations={"readOnlyHint": False})
    async def drama_mix(identity: str, voices: list, bed: str = "", name: str = "", options: dict | None = None,
                        made_for: str = "") -> dict:
        """MIX AN AUDIO DRAMA: voice takes in order, an optional bed ducked under them, one mastered file.

        Words we reach for: combine voice takes, audio play, podcast mix, background music under speech,
        sidechain ducking, loudness normalise, master the audio, reverb, room sound, assemble dialogue.
        voices: the takes in the order they are heard. Each is a path, or {path, gap_s (silence before
          it; 0.35 s, the first one waits lead_in_s), gain_db, trim: true}.
        bed: music or ambience under everything: looped or cut to length, faded in and out, and ducked
          (sidechain) whenever a voice speaks.
        options: lufs (-16), bed_db (-15: the bed's loudness under the voices before ducking), duck
          (light | normal | deep: about 6, 9 or 13 dB under a line), room (none | small | hall),
          trim (true trims every take's head, tail and long pauses), max_pause_s (0.6), lead_in_s,
          tail_s, fade_in_s, fade_out_s, loop_bed (true), format (mp3 | wav).
        A NEW file in your studio work folder; nothing is overwritten. Up to 4 minutes of takes mix while
        you wait and come back with the measured LUFS and true peak; longer returns a job id and wakes you.
        ffmpeg only. Spends nothing.
        """
        return await _hand(globals()["drama_mix"], identity, voices, bed, name, options, made_for,
                           refused="Not mixed")

    @mcp.tool(annotations={"readOnlyHint": False})
    async def voice_trim(identity: str, path: str, max_pause_s: float = MAX_PAUSE_S, name: str = "") -> dict:
        """TRIM A VOICE TAKE: cut the silence at its start and end, and shorten its long pauses.

        Words we reach for: strip silence, remove dead air, shorten pauses, tidy a recording,
        trim the start and end, tighten a voice line, silence removal, gap cut.
        path: one take (mp3, wav, m4a, flac, ogg). max_pause_s: no pause inside it lasts longer (0.6 s).
        Head silence becomes 0.05 s and the tail 0.1 s. A NEW file in your studio work folder; the original
        is untouched. ffmpeg only.
        """
        return await _hand(globals()["voice_trim"], identity, path, max_pause_s, name, refused="Not trimmed")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "mix":
        print(json.dumps(mix_render(json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))), indent=2))
    else:
        sys.exit("usage: python -m services.studio_sound mix <plan.json>")
