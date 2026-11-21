"""Cutting with plain ffmpeg: trim, join, put a song under a video, fade, frames to a video; and media_info.

Every cut writes a NEW file into the maker's work folder (``STUDIO_HOME/work/<maker>/``). Nothing is
ever overwritten: the name is checked first and ffmpeg runs with ``-n``. Encodes are H.264
yuv420p with a bitrate ceiling (``-maxrate 12M``), so a grainy or noisy clip can't balloon to
hundreds of megabytes, and AAC sound. The reply carries ``megabytes`` and ``took_seconds``.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

from . import config
from .common import (AUDIO_EXT, IMAGE_EXT, VIDEO_EXT, StudioRefused, ffprobe_json, inside,
                     maker as maker_label, next_free, plain_word, readable, run, slug, unused)

CUT_VERBS = ("trim", "merge", "swap_audio", "fade", "from_frames")
CUT_TRANSITIONS = ("fade", "dissolve", "wipe-left", "wipe-right", "wipe-up", "wipe-down")   # merge's transition
_XFADE = {"fade": "fade", "dissolve": "dissolve", "wipe-left": "wipeleft", "wipe-right": "wiperight",
          "wipe-up": "wipeup", "wipe-down": "wipedown"}
ENCODE = ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
          "-maxrate", "12M", "-bufsize", "24M", "-movflags", "+faststart"]
AUDIO_OUT = ["-c:a", "aac", "-b:a", "192k"]
CUT_LIMIT_S = 1500
MB = 1_048_576       # "megabytes" as file browsers count them


def _opt_number(options: dict, name: str, lo: float, hi: float):
    if options.get(name) in (None, ""):
        return None
    if isinstance(options[name], bool):
        raise StudioRefused(f"{name} should be a number, not {options[name]}.")
    try:
        n = float(options[name])
    except (TypeError, ValueError):
        raise StudioRefused(f"{name} should be a number, not '{options[name]}'.") from None
    if not lo <= n <= hi:
        raise StudioRefused(f"{name} should be between {lo:g} and {hi:g}.")
    return n


def _probe(path: Path) -> dict:
    """seconds, width, height, fps, has_audio, has_video (a cover picture in a song is not video)."""
    data = ffprobe_json(path)
    out = {"seconds": float(data.get("format", {}).get("duration") or 0), "has_audio": False, "has_video": False}
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic") \
                and path.suffix.lower() not in AUDIO_EXT and not out["has_video"]:
            num, _, den = str(s.get("avg_frame_rate") or "0/1").partition("/")
            try:
                fps = float(num) / float(den or 1) if float(den or 1) else 0.0
            except ValueError:
                fps = 0.0
            out.update(has_video=True, width=int(s.get("width") or 0), height=int(s.get("height") or 0),
                       fps=round(fps, 3) or 30.0)
        elif s.get("codec_type") == "audio":
            out["has_audio"] = True
    return out


def _even(n: int) -> int:
    return max(2, int(n) // 2 * 2)


def cut_command(verb: str, inputs: list[Path], options: dict, out: Path, probes: list[dict] | None = None) -> list[str]:
    """The one ffmpeg command a cut needs. No side effects (probes may be passed in by tests)."""
    ff = [config.load().ffmpeg, "-n", "-hide_banner", "-v", "error"]
    probes = probes if probes is not None else [_probe(p) for p in inputs]
    if verb == "trim":
        if len(inputs) != 1:
            raise StudioRefused("trim takes one video.")
        start = _opt_number(options, "start", 0, 86400)
        end = _opt_number(options, "end", 0, 86400)
        dur = _opt_number(options, "duration", 0.05, 86400)
        if start is None and end is None and dur is None:
            raise StudioRefused("trim needs start, end or duration (seconds) in options.")
        start = start or 0.0
        if end is not None:
            if end <= start:
                raise StudioRefused("trim's end should be after its start.")
            dur = end - start
        cmd = ff + ["-ss", f"{start:.3f}", "-i", str(inputs[0])]
        if dur is not None:
            cmd += ["-t", f"{dur:.3f}"]
        if options.get("accurate", True) is False:
            return cmd + ["-c", "copy", str(out)]          # fast, but cuts land on the nearest keyframe
        return cmd + ENCODE + (AUDIO_OUT if probes[0]["has_audio"] else ["-an"]) + [str(out)]
    if verb == "merge":
        if len(inputs) < 2:
            raise StudioRefused("merge takes two or more videos, in order.")
        if not all(p["has_video"] for p in probes):
            raise StudioRefused("merge joins videos; one of the inputs has no picture.")
        transition = plain_word(options.get("transition"))
        if transition and transition not in CUT_TRANSITIONS:
            raise StudioRefused(f"transition should be one of {', '.join(CUT_TRANSITIONS)}, not "
                                f"'{options['transition']}'.")
        td = _opt_number(options, "transition_duration", 0.05, 10) or 0.6
        w, h = _even(probes[0]["width"]), _even(probes[0]["height"])
        fps = probes[0].get("fps") or 30.0
        cmd = list(ff)
        for p in inputs:
            cmd += ["-i", str(p)]
        parts = []
        for i, pr in enumerate(probes):
            parts.append(f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,"
                         f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,fps={fps:g},format=yuv420p,setsar=1[v{i}]")
            if pr["has_audio"]:
                parts.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo[a{i}]")
            else:   # a clip with no sound gets silence, so the joined sound stays in step
                parts.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{pr['seconds']:.3f}[a{i}]")
        n = len(inputs)
        if not transition:
            parts.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vout][aout]")
        else:
            shortest = min(pr["seconds"] for pr in probes)
            if td * 2 >= shortest:
                raise StudioRefused(f"A {td:g} s transition is too long for a {shortest:.1f} s clip.")
            v_prev, a_prev, offset = "v0", "a0", 0.0
            for i in range(1, n):
                offset += probes[i - 1]["seconds"] - td
                v_next, a_next = (f"vx{i}", f"ax{i}") if i < n - 1 else ("vout", "aout")
                parts.append(f"[{v_prev}][v{i}]xfade=transition={_XFADE[transition]}:duration={td:.3f}:"
                             f"offset={offset:.3f}[{v_next}]")
                parts.append(f"[{a_prev}][a{i}]acrossfade=d={td:.3f}[{a_next}]")
                v_prev, a_prev = v_next, a_next
        return cmd + ["-filter_complex", ";".join(parts), "-map", "[vout]", "-map", "[aout]"] \
            + ENCODE + AUDIO_OUT + [str(out)]
    if verb == "swap_audio":
        if len(inputs) != 2 or not probes[0]["has_video"] or inputs[1].suffix.lower() not in AUDIO_EXT:
            raise StudioRefused("swap_audio takes [video, audio], in that order.")
        vdur = probes[0]["seconds"]
        volume = _opt_number(options, "volume", 0, 2)
        fade_in = _opt_number(options, "fade_in", 0, 60)
        fade_out = _opt_number(options, "fade_out", 0, 60)
        start_time = _opt_number(options, "start_time", 0, 86400) or 0.0
        chain = ["aresample=48000", "aformat=channel_layouts=stereo"]
        if volume is not None:
            chain.append(f"volume={volume:g}")
        if fade_in:
            chain.append(f"afade=t=in:d={fade_in:g}")
        if fade_out:
            chain.append(f"afade=t=out:st={max(0.0, vdur - fade_out):.3f}:d={fade_out:g}")
        cmd = ff + ["-i", str(inputs[0]), "-ss", f"{start_time:.3f}", "-i", str(inputs[1])]
        if options.get("mix") and probes[0]["has_audio"]:
            graph = f"[1:a]{','.join(chain)}[song];[0:a][song]amix=inputs=2:duration=first:normalize=0[aout]"
        else:
            graph = f"[1:a]{','.join(chain)}[aout]"
        return cmd + ["-filter_complex", graph, "-map", "0:v:0", "-map", "[aout]", "-c:v", "copy"] \
            + AUDIO_OUT + ["-t", f"{vdur:.3f}", "-movflags", "+faststart", str(out)]
    if verb == "fade":
        if len(inputs) != 1:
            raise StudioRefused("fade takes one video.")
        fade_in = _opt_number(options, "fade_in", 0, 60)
        fade_out = _opt_number(options, "fade_out", 0, 60)
        if not fade_in and not fade_out:
            raise StudioRefused("fade needs fade_in and/or fade_out (seconds) in options.")
        dur = probes[0]["seconds"]
        vf, af = [], []
        if fade_in:
            vf.append(f"fade=t=in:st=0:d={fade_in:g}")
            af.append(f"afade=t=in:st=0:d={fade_in:g}")
        if fade_out:
            st = max(0.0, dur - fade_out)
            vf.append(f"fade=t=out:st={st:.3f}:d={fade_out:g}")
            af.append(f"afade=t=out:st={st:.3f}:d={fade_out:g}")
        cmd = ff + ["-i", str(inputs[0]), "-vf", ",".join(vf)]
        if probes[0]["has_audio"]:
            cmd += ["-af", ",".join(af)] + AUDIO_OUT
        else:
            cmd += ["-an"]
        return cmd + ENCODE + [str(out)]
    raise StudioRefused(f"verb should be one of {', '.join(CUT_VERBS)}, not '{verb}'.")


def frames_command(folder: Path, options: dict, out: Path) -> list[str]:
    pattern = str(options.get("pattern") or "")
    if not pattern:
        numbered = sorted(p for p in folder.iterdir() if re.search(r"\d+\.(png|jpe?g)$", p.name, re.I))
        if not numbered:
            raise StudioRefused(f"No numbered png/jpg frames in {folder}.")
        m = re.search(r"^(.*?)(\d+)(\.[A-Za-z]+)$", numbered[0].name)
        pattern = f"{m.group(1)}%0{len(m.group(2))}d{m.group(3)}"
        options = dict(options, start=options.get("start", int(m.group(2))))
    if not re.fullmatch(r"[A-Za-z0-9_.%-]+", pattern):
        raise StudioRefused("pattern should look like %05d.png or frame_%04d.jpg.")
    fps = _opt_number(options, "fps", 1, 120) or 30
    crf = int(_opt_number(options, "crf", 1, 51) or 18)
    start = int(_opt_number(options, "start", 0, 10_000_000) or 0)
    cmd = [config.load().ffmpeg, "-n", "-hide_banner", "-v", "error", "-framerate", f"{fps:g}",
           "-start_number", str(start), "-i", str(folder / pattern)]
    audio = str(options.get("audio") or "").strip()
    if audio:
        cmd += ["-i", str(readable(audio, "audio"))]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(crf),
            "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2"]
    if audio:
        cmd += AUDIO_OUT + ["-shortest"]
    return cmd + [str(out)]


def _out_path(work: Path, name: str, made_up: str) -> Path:
    """A name you chose is refused if it exists; a made-up name steps to _2, _3 (never overwrites)."""
    if name:
        return unused(work / f"{name}.mp4")
    return next_free(work, made_up, ".mp4")


def video_cut(identity: str = "", verb: str = "", inputs=None, options: dict | None = None,
              out_name: str = "") -> dict:
    who = maker_label(identity)
    verb = str(verb or "").strip().lower().replace("-", "_")
    options = dict(options or {})
    if isinstance(inputs, str):
        inputs = [inputs]
    if not inputs:
        raise StudioRefused("Name the file(s) to cut in inputs.")
    if verb not in CUT_VERBS:
        raise StudioRefused(f"verb should be one of {', '.join(CUT_VERBS)}, not '{verb}'.")
    name = slug(out_name)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    work = config.load().work_dir(who)
    if verb == "from_frames":
        folder = Path(str(inputs[0]).strip().strip('"')).expanduser().resolve()
        if not folder.is_dir() or not inside(folder, config.load().read_roots()):
            raise StudioRefused(f"from_frames takes one folder of numbered frames; {folder} isn't one I can read.")
        out = _out_path(work, name, f"{slug(folder.name)}_{stamp}")
        cmd, sources = frames_command(folder, options, out), [folder]
    else:
        sources = [readable(p, "input") for p in inputs]
        out = _out_path(work, name, f"{slug(sources[0].stem)}_{verb}_{stamp}")
        cmd = cut_command(verb, sources, options, out)
    began = time.monotonic()
    proc = run(cmd, timeout=CUT_LIMIT_S)
    took = round(time.monotonic() - began, 1)
    if proc.returncode != 0 or not out.is_file() or not out.stat().st_size:
        out.unlink(missing_ok=True)
        said = (proc.stderr or proc.stdout or "").strip()[-500:]
        raise StudioRefused(f"The {verb} didn't come out: {said or 'no message'}")
    result = media_info(str(out))
    result.update(verb=verb, made_from=[str(s) for s in sources], took_seconds=took,
                  next_step=f"film_look(what='{out}') to see it. It is a working file in your work folder.")
    return result


def _loudness(path: Path) -> dict:
    """Integrated loudness (LUFS) and true peak, measured by ffmpeg's loudnorm in one pass."""
    proc = run([config.load().ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
                "loudnorm=print_format=json", "-f", "null", "-"], timeout=600)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr or "", re.S)
    if not m:
        return {"loudness_note": "ffmpeg couldn't measure the loudness (is there any sound?)."}
    data = json.loads(m.group(0))
    try:
        return {"lufs": float(data["input_i"]), "true_peak_db": float(data["input_tp"]),
                "loudness_range": float(data["input_lra"]),
                "loudness_note": "Music services usually play songs at about -14 LUFS; spoken pieces sit nearer -16."}
    except (KeyError, ValueError):
        return {"loudness_note": "ffmpeg couldn't measure the loudness (is there any sound?)."}


def media_info(path: str, loudness: bool = False) -> dict:
    p = readable(path)
    out = {"ok": True, "path": str(p), "bytes": p.stat().st_size,
           "megabytes": round(p.stat().st_size / MB, 2)}
    if p.suffix.lower() in IMAGE_EXT:
        from PIL import Image
        with Image.open(p) as im:
            out.update(kind="picture", width=im.width, height=im.height, mode=im.mode,
                       frames=getattr(im, "n_frames", 1))
        return out
    data = ffprobe_json(p)
    out["seconds"] = round(float(data.get("format", {}).get("duration") or 0), 3)
    for s in data.get("streams", []):
        # A song's embedded cover picture shows up as a "video" stream; it is a cover, not a video.
        cover = (s.get("disposition") or {}).get("attached_pic") or p.suffix.lower() in AUDIO_EXT
        if s.get("codec_type") == "video" and cover:
            out["cover_art"] = True
        elif s.get("codec_type") == "video" and "width" not in out:
            num, _, den = str(s.get("avg_frame_rate") or "0/1").partition("/")
            try:
                fps = round(float(num) / float(den or 1), 3) if float(den or 1) else 0
            except ValueError:
                fps = 0
            out.update(kind="video", width=s.get("width"), height=s.get("height"), fps=fps,
                       video_codec=s.get("codec_name"), pixel_format=s.get("pix_fmt"),
                       frames=int(s["nb_frames"]) if str(s.get("nb_frames", "")).isdigit() else None)
        elif s.get("codec_type") == "audio" and "audio_codec" not in out:
            out.update(audio_codec=s.get("codec_name"), sample_rate=s.get("sample_rate"),
                       channels=s.get("channels"))
    out.setdefault("kind", "audio" if "audio_codec" in out else "unknown")
    if out["kind"] == "video" and "audio_codec" not in out:
        out["note"] = "This video has no sound."
    elif loudness:
        out.update(_loudness(p))
    return out


def register(mcp) -> None:
    import asyncio
    from .core_tools import refusing

    @mcp.tool(name="video_cut", annotations={"readOnlyHint": False})
    @refusing("Not cut: ")
    async def video_cut_tool(identity: str = "", verb: str = "", inputs: list[str] | str | None = None,
                             options: dict | None = None, out_name: str = "") -> dict:
        """CUT A VIDEO: trim it, join clips, put a song under it, fade it, or turn frames into a video.

        Words to reach for: trim the video, cut the first ten seconds, join these clips, merge, put
        the song under the video, swap the sound, fade out, crossfade, frames to mp4.
        verb and what goes in inputs (paths) and options:
          trim: [video]; options start, end or duration in seconds (accurate=false copies without
            re-encoding: faster, but the cut lands on the nearest keyframe).
          merge: [video, video, ...] in order; options transition (fade, dissolve, wipe-left,
            wipe-right, wipe-up, wipe-down; blank = a straight cut) and transition_duration (s).
            Clips are fitted to the first clip's size; a clip with no sound gets silence.
          swap_audio: [video, audio]; options volume (0-2), fade_in, fade_out, start_time (seconds
            into the song to begin from), mix=true (keep the video's own sound under the song).
          fade: [video]; options fade_in and/or fade_out (seconds), picture and sound together.
          from_frames: [folder of numbered png/jpg frames]; options fps (30), crf (18), pattern
            (%05d.png), start, audio (a path).
        out_name: the new file's name (blank = made from the input and the verb). A new file always,
          in your work folder; nothing is overwritten. The reply has megabytes and took_seconds.
          For words on a video, grain, a vignette, speed, a new size, a crop or a moving still use
          video_dress.
        identity: who is making this (any name; it names the work folder).
        """
        return await asyncio.to_thread(video_cut, identity, verb, inputs, options, out_name)

    @mcp.tool(name="media_info", annotations={"readOnlyHint": True})
    @refusing("Not read: ")
    async def media_info_tool(identity: str = "", path: str = "", loudness: bool = False) -> dict:
        """WHAT IS THIS FILE: a video's length, size, frame rate and sound; a song's length and sound;
        a picture's size.

        Words to reach for: how long is it, what resolution, frame rate, is there sound, how loud
        is the song, LUFS, file size, check the render.
        path: a video, song or picture in a folder the studio reads.
        loudness: true also measures loudness (LUFS and true peak) with ffmpeg.
        A song with cover art is reported as audio with cover_art: true (its picture is a cover,
        not a video). Reads only.
        """
        return await asyncio.to_thread(media_info, path, loudness)
