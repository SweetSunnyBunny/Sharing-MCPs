"""video_dress on plain ffmpeg (services/studio_dress.py). Synthetic clips and a picture drawn
inside the test only, no real media. What the eye would notice is checked by measuring real frames:
grain survives the encode, film and digital differ in colour, a slow pan follows its ease without
steps, words land where they were put and read as written, and speed keeps picture and sound the
same length."""

import json
import math
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image, ImageDraw

from services import film_door as door
from services import studio_dress as dress
from services import studio_hands as hands
from services import studio_picture as sp
from services import studio_vocabulary as vocab

FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")
PROBE = {"seconds": 4.0, "has_audio": True, "has_video": True, "width": 640, "height": 360, "fps": 25.0}
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg isn't on this machine")


@pytest.fixture
def house(tmp_path):
    with patch.object(hands, "WORK", tmp_path / "work"), \
            patch.object(hands, "_read_roots", lambda: [tmp_path]), \
            patch.object(door, "FILMS", tmp_path / "films"), \
            patch.object(door, "JOBS", tmp_path / "jobs"):
        yield tmp_path


def _no_subprocess(*a, **k):
    raise AssertionError("nothing should have run")


def _make(args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True, capture_output=True)


def _frames(video, first, count, folder: Path, tag: str):
    folder.mkdir(parents=True, exist_ok=True)
    _make(["-i", str(video), "-vf", f"select='between(n\\,{first}\\,{first + count - 1})'", "-vsync", "0",
           str(folder / f"{tag}_%03d.png")])
    return [np.asarray(Image.open(p).convert("RGB")).astype(float) for p in sorted(folder.glob(f"{tag}_*.png"))]


def _ycbcr_std(arrs):
    out = []
    for a in arrs:
        h, w = a.shape[:2]
        p = a[h // 4: 3 * h // 4, w // 4: 3 * w // 4]
        r, g, b = p[..., 0], p[..., 1], p[..., 2]
        out.append(((0.299 * r + 0.587 * g + 0.114 * b).std(), (-0.1687 * r - 0.3313 * g + 0.5 * b).std(),
                    (0.5 * r - 0.4187 * g - 0.0813 * b).std()))
    return np.mean(out, axis=0)


def _shift(a, b):
    """Sub-pixel horizontal shift of b against a (content moving right is positive)."""
    ga = (a * [0.299, 0.587, 0.114]).sum(axis=2)
    gb = (b * [0.299, 0.587, 0.114]).sum(axis=2)
    h = ga.shape[0]
    pa = ga[h // 3: 2 * h // 3].mean(axis=0)
    pb = gb[h // 3: 2 * h // 3].mean(axis=0)
    pa, pb, n = pa - pa.mean(), pb - pb.mean(), len(pa)
    lags = list(range(-8, 9))
    s = np.array([np.dot(pa[:n - k], pb[k:]) / (n - k) if k >= 0 else np.dot(pa[-k:], pb[:n + k]) / (n + k)
                  for k in lags])
    i = int(s.argmax())
    frac = 0.5 * (s[i - 1] - s[i + 1]) / (s[i - 1] - 2 * s[i] + s[i + 1]) if 0 < i < len(s) - 1 else 0.0
    return lags[i] + frac


# ── the arithmetic and the commands, with no ffmpeg run ────────────────────

def test_filter_values_survive_both_levels_of_quoting():
    assert dress.filter_value("C:/Fonts/a.ttf") == "'C\\:/Fonts/a.ttf'"
    quoted = dress.filter_value("C:/it's, [a]; 100%/f.ttf")
    assert quoted.startswith("'") and quoted.endswith("'") and "\\:" in quoted and "'\\''" in quoted


def test_atempo_chains_stay_in_range_and_multiply_to_the_factor():
    for factor in (0.25, 0.3, 0.5, 0.8, 1, 1.5, 2, 3, 4):
        stages = [float(s.split("=")[1]) for s in dress._atempo(factor).split(",")]
        assert all(0.5 <= s <= 2 for s in stages)
        assert math.prod(stages) == pytest.approx(factor, abs=1e-4)


def test_resize_never_stretches_and_takes_every_documented_call():
    land = dict(PROBE, width=1920, height=1080)
    assert dress.resize_frame(land, {"aspect": "9:16"}) == (608, 1080, "cover")
    assert dress.resize_frame(land, {"aspect": "1:1", "fit": "contain"}) == (1920, 1920, "contain")
    assert dress.resize_frame(land, {"aspect": "9:16", "quality": "high"}) == (1080, 1920, "cover")
    assert dress.resize_frame(land, {"quality": "medium"}) == (1280, 720, "cover")
    assert dress.resize_frame(land, {"width": 960}) == (960, 540, "cover")
    assert dress.resize_frame(land, {"aspect": "9:16", "width": 1080}) == (1080, 1920, "cover")
    assert dress.resize_frame(land, {"aspect": " 16:9 ", "fit": " COVER "})[2] == "cover"
    for options, says in (({}, "needs width"), ({"aspect": "3:2"}, "aspect should be"),
                          ({"aspect": "1:1", "width": 50, "height": 60}, "not both"),
                          ({"quality": "max"}, "quality should be"), ({"aspect": "1:1", "fit": "stretch"}, "fit should be")):
        with pytest.raises(hands.StudioRefused, match=says):
            dress.resize_frame(land, options)


def test_every_verb_is_one_ffmpeg_command_that_never_overwrites_and_runs_no_kino(tmp_path):
    src, out = Path("in.mp4"), tmp_path / "out.mp4"
    cases = {"grain": ({"mode": "digital", "static": True}, "noise="),
             "vignette": ({"intensity": 0.6}, "blend=all_mode=multiply"),
             "speed": ({"factor": 3}, "atempo=2,atempo=1.5"),
             "resize": ({"aspect": "4:5"}, "crop="),
             "crop": ({"width": 200, "height": 100}, "crop=200:100:220:130"),
             "extract_audio": ({"format": "flac"}, "flac"),
             "ken_burns": ({"move": "left", "seconds": 2}, "perspective=")}
    for verb, (options, expect) in cases.items():
        cmd, _ = dress.dress_command(verb, src, options, out, dict(PROBE), tmp_path)
        assert cmd[0] == "ffmpeg" and "-n" in cmd and "-y" not in cmd and cmd[-1] == str(out), verb
        assert expect in " ".join(cmd), verb
        assert str(hands.KINO) not in cmd
    assert (tmp_path / "vignette_mask.png").is_file()
    silent = dict(PROBE, has_audio=False)
    cmd, _ = dress.dress_command("speed", src, {"factor": 0.5}, out, silent, tmp_path)
    assert "-an" in cmd and "atempo" not in " ".join(cmd) and "-c:a" not in cmd
    with pytest.raises(hands.StudioRefused, match="no sound"):
        dress.dress_command("extract_audio", src, {}, out, silent, tmp_path)


def test_grain_modes_differ_and_encode_with_grain_tuning_under_the_ceiling(tmp_path):
    def vf(options):
        cmd, said = dress.dress_command("grain", Path("in.mp4"), options, tmp_path / "o.mp4", dict(PROBE), tmp_path)
        return cmd, cmd[cmd.index("-vf") + 1], said

    cmd, film, said = vf({})
    assert said["intensity"] == 0.1 and said["mode"] == "film"          # 0.05 would barely survive the encode
    assert film.endswith("noise=c0s=10:c0f=t+u")                         # brightness only
    assert cmd[cmd.index("-tune") + 1] == "grain" and cmd[cmd.index("-crf") + 1] == str(sp.GRAIN_CRF)
    assert cmd[cmd.index("-maxrate") + 1] == sp.VIDEO_MAXRATE
    _, digital, _ = vf({"mode": "Digital", "intensity": 0.2})
    assert "c0s=20" in digital and "c1s=10" in digital and "c2s=10" in digital   # chroma at half strength
    _, color, _ = vf({"mode": "color", "static": True})
    assert color.endswith("noise=alls=10:allf=u")
    assert film != digital


def test_ken_burns_moves_ease_on_a_sub_pixel_window():
    for move in dress.KEN_BURNS_MOVES:
        vf, w, h, frames, fps, said = dress.ken_burns_filter({"move": f" {move.upper()} ", "seconds": 2, "fps": 25})
        assert (w, h, frames) == (1920, 1080, 50)
        assert "interpolation=cubic:eval=frame" in vf and "cos(PI*in/49)" in vf
        assert "zoompan" not in vf and "random" not in vf
    for bad in ({"move": "spiral"}, {"size": "huge"}, {"zoom": 3}):
        with pytest.raises(hands.StudioRefused):
            dress.ken_burns_filter(bad)


def test_every_position_word_is_taken():
    for word in dress.POSITIONS:
        assert dress._position(word) == word
    for said, means in (("bottom", "bottom-center"), ("top", "top-center"), ("middle", "center"),
                        ("centre", "center"), ("top-centre", "top-center"), ("Bottom Right", "bottom-right"),
                        ("", "bottom-center"), (None, "bottom-center")):
        assert dress._position(said) == means
    with pytest.raises(hands.StudioRefused, match="position should be one of"):
        dress._position("upstairs")


def test_colours_by_name_or_hex():
    assert dress._color("#fff6e6") == "0xFFF6E6"
    assert dress._color("FFF6E6") == "0xFFF6E6"          # a hex without its # is taken too
    assert dress._color("") == "white" and dress._color("Gold") == "gold"
    with pytest.raises(hands.StudioRefused):
        dress._color("rgb(1,2,3)")


def test_words_are_kept_as_written_straight_quotes_and_all():
    assert dress.clean_words("  Don't\tstop:  50%,\r\n\"yes\"\u200d ") == "Don't stop: 50%,\n\"yes\""
    assert dress.clean_words("\n\n") == ""
    assert not hasattr(sp, "curly")                       # no quote is rewritten anywhere


def test_no_font_file_is_a_plain_refusal_never_a_bare_drawtext(tmp_path):
    # ffmpeg's drawtext with no font file can crash with no message.
    with patch.object(dress, "house_fonts", lambda: []):
        with pytest.raises(hands.StudioRefused, match="couldn't find a font file"):
            dress.text_plan("hello", 640, 360, {}, None)


def test_the_studio_font_leads_when_it_is_there(tmp_path):
    georgia = Path(r"C:\Windows\Fonts\georgia.ttf")
    if not georgia.is_file():
        pytest.skip("no Georgia on this machine to stand in for the studio's")
    shutil.copy(georgia, tmp_path / "georgia.ttf")          # tests run on a throwaway data folder
    with patch.object(hands, "HF_FONTS", tmp_path):
        faces, why = dress.pick_faces(30, None)
    assert faces[0].path == tmp_path / "georgia.ttf" and "Georgia" in why
    assert len(faces) > 1                                     # the others fill in what Georgia can't draw


def test_two_dressings_in_one_second_step_on_instead_of_refusing(house):
    (house / "clip.mp4").write_bytes(b"v")
    work = hands.WORK / "river"
    with patch.object(dress, "_probe", lambda p: dict(PROBE)), \
            patch.object(sp, "_encode_with_audio_fallback", lambda cmd, out, timeout: (
                Path(cmd[-1]).write_bytes(b"x"), subprocess.CompletedProcess(cmd, 0, "", ""))[1]), \
            patch.object(hands, "media_info", lambda p: {"ok": True, "path": p}), \
            patch.object(dress, "datetime") as clock:
        clock.now.return_value.strftime.return_value = "20261121_120000"
        a = dress.video_dress("river", "crop", str(house / "clip.mp4"), {"width": 100, "height": 100})
        b = dress.video_dress("river", "crop", str(house / "clip.mp4"), {"width": 100, "height": 100})
    assert Path(a["path"]) == work / "clip_crop_20261121_120000.mp4"
    assert Path(b["path"]) == work / "clip_crop_20261121_120000_2.mp4"


def test_refusals_come_before_anything_runs(house):
    (house / "clip.mp4").write_bytes(b"v")
    Image.new("RGB", (8, 8)).save(house / "still.png")
    with patch.object(subprocess, "run", _no_subprocess):
        for verb, inp, says in (("sparkle", "clip.mp4", "verb should be one of"),
                                ("ken_burns", "clip.mp4", "one still picture"),
                                ("grain", "still.png", "use verb ken_burns"),
                                ("grain", "nowhere.mp4", "There is no input")):
            with pytest.raises(hands.StudioRefused, match=says):
                dress.video_dress("river", verb, str(house / inp), {})
        with pytest.raises(hands.StudioRefused, match="options should be"):
            dress.video_dress("river", "grain", str(house / "clip.mp4"), "lots")
        with pytest.raises(hands.StudioRefused):
            dress.video_dress("nobody", "grain", str(house / "clip.mp4"), {})
    for word in ("KenBurns", "noise", " Audio "):          # the forgiving verb names still reach the input check
        with pytest.raises(hands.StudioRefused, match="There is no input"):
            dress.video_dress("river", word, str(house / "nowhere.mp4"))


def test_every_option_is_sorted_by_the_vocabulary():
    tools = vocab.studio_vocabulary()["tools"]
    assert tools["video_dress"]["verb"]["words"] == list(dress.DRESS_VERBS)
    assert tools["video_dress"]["position"]["words"] == list(dress.POSITIONS)
    assert tools["video_dress"]["fit"]["words"] == list(dress.RESIZE_FITS)
    assert tools["video_dress"]["fit"]["default"] == "cover"
    worded = {e[1] for e in vocab.OPTIONS if e[0] == "video_dress"}
    for verb, names in dress.DRESS_OPTIONS.items():
        for name in names:
            assert name in worded or f"{name}@video_dress" in vocab.FREE_ARGS, \
                f"video_dress's {verb} option {name} is neither a listed word nor a free value"
    assert "video_dress" in vocab.studio_vocabulary("dressing")["tools"]


def test_the_wrapper_still_sits_in_studio_picture_and_calls_studio_dress():
    source = Path(sp.__file__).read_text(encoding="utf-8")
    wrapper = source[source.index("async def video_dress("):source.index("async def shot_map(")]
    assert "studio_dress.video_dress" in wrapper and "refused=\"Not dressed\"" in wrapper
    assert "kino" not in wrapper.lower().split('"""')[2]


# ── real ffmpeg, synthetic media ──────────────────────────────────────────

@pytest.fixture
def media(house):
    clips = house / "clips"
    clips.mkdir()
    out = {"clip": clips / "clip.mp4", "mute": clips / "mute.mp4", "grey": clips / "grey.mp4",
           "still": clips / "grid.png"}
    _make(["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=3", "-f", "lavfi", "-i",
           "sine=frequency=440:duration=3", "-shortest", "-pix_fmt", "yuv420p", str(out["clip"])])
    _make(["-f", "lavfi", "-i", "smptebars=size=320x240:rate=25:duration=2", "-pix_fmt", "yuv420p", str(out["mute"])])
    _make(["-f", "lavfi", "-i", "color=c=0x808080:size=640x360:rate=25:duration=2", "-pix_fmt", "yuv420p",
           "-c:v", "libx264", "-crf", "10", str(out["grey"])])
    im = Image.new("RGB", (1200, 700), (28, 36, 64))
    draw = ImageDraw.Draw(im)
    for x in range(0, 1200, 37):
        draw.line([(x, 0), (x + 60, 700)], fill=(220, 200, 160), width=3)
    im.save(out["still"])
    return out


@needs_ffmpeg
def test_every_verb_makes_a_new_file_in_the_work_folder_and_leaves_no_scratch(media):
    work = hands.WORK / "river"
    for verb, src, options, kind in (
            ("text", "clip", {"text": "hello there"}, "video"),
            ("grain", "clip", {"intensity": 0.2, "mode": "color"}, "video"),
            ("vignette", "clip", {}, "video"),
            ("speed", "clip", {"factor": 2}, "video"),
            ("resize", "clip", {"aspect": "1:1"}, "video"),
            ("crop", "clip", {"width": 320, "height": 200, "x": 0, "y": 0}, "video"),
            ("extract_audio", "clip", {"format": "wav"}, "audio"),
            ("ken_burns", "still", {"seconds": 1, "size": "320x180", "move": "up"}, "video")):
        r = dress.video_dress("river", verb, str(media[src]), options)
        assert Path(r["path"]).parent == work and r["kind"] == kind, verb
        assert "studio_publish" in r["next_step"] and "took_seconds" in r and "megabytes" in r
        assert "job_id" not in r
    assert not list(work.glob(".dress_*")), "scratch files were left"
    square = dress.video_dress("river", "resize", str(media["clip"]), {"aspect": "1:1"})
    assert (square["width"], square["height"]) == (360, 360) and "nothing is stretched" in square["fitted"]
    aac = dress.video_dress("river", "extract_audio", str(media["clip"]), {"format": " AAC "})
    assert aac["path"].endswith(".aac")                    # aac makes a .aac file
    unused = dress.video_dress("river", "speed", str(media["clip"]), {"factor": 2, "pitch": 1})
    assert unused["options_not_used"] == ["pitch"] and "factor" in unused["note_options"]


@needs_ffmpeg
def test_a_chosen_name_is_never_overwritten(media):
    dress.video_dress("river", "vignette", str(media["clip"]), {}, out_name="dark corners")
    with pytest.raises(hands.StudioRefused, match="never overwrites"):
        dress.video_dress("river", "vignette", str(media["clip"]), {}, out_name="dark corners")


@needs_ffmpeg
def test_grain_survives_the_encode(media, house):
    """On a flat grey 1280x720 clip at 0.1, crf 23 alone kept 29% of the grain and -tune grain 44%.
    Here on 640x360 the same comparison, against the noise the filter made."""
    raw = _ycbcr_std(_frames_filtered(media["grey"], "noise=c0s=10:c0f=t+u", house / "raw"))[0]
    r = dress.video_dress("river", "grain", str(media["grey"]), {})       # the default, 0.1
    kept_now = _ycbcr_std(_frames(r["path"], 10, 6, house / "f", "now"))[0] / raw
    old = house / "old.mp4"
    _make(["-i", str(media["grey"]), "-vf", "format=yuv420p,noise=c0s=10:c0f=t+u", *sp.video_encode(sp.GRAIN_CRF), str(old)])
    kept_old = _ycbcr_std(_frames(old, 10, 6, house / "f", "old"))[0] / raw
    assert kept_now > 0.35, f"only {kept_now:.0%} of the grain survived"
    assert kept_now > kept_old + 0.08, (kept_now, kept_old)


def _frames_filtered(video, noise, folder):
    folder.mkdir(parents=True, exist_ok=True)
    _make(["-i", str(video), "-vf", f"format=yuv420p,{noise},select='between(n\\,10\\,15)'", "-vsync", "0",
           str(folder / "raw_%03d.png")])
    return [np.asarray(Image.open(p).convert("RGB")).astype(float) for p in sorted(folder.glob("raw_*.png"))]


@needs_ffmpeg
def test_film_and_digital_grain_differ_in_colour(media, house):
    stds = {}
    for mode in ("film", "digital"):
        r = dress.video_dress("river", "grain", str(media["grey"]), {"intensity": 0.2, "mode": mode})
        stds[mode] = _ycbcr_std(_frames(r["path"], 10, 4, house / "m", mode))
    assert stds["film"][1] < 0.3 and stds["film"][2] < 0.3            # brightness only
    assert stds["digital"][1] > 0.6 and stds["digital"][2] > 0.6      # chroma speckle
    assert stds["digital"][0] > 2 and stds["film"][0] > 2


@needs_ffmpeg
def test_a_slow_pan_follows_its_ease_without_steps(media, house):
    r = dress.video_dress("river", "ken_burns", str(media["still"]),
                          {"move": "right", "seconds": 4, "fps": 25, "size": "640x360"})
    n, first = 100, 44
    arrs = _frames(r["path"], first, 12, house / "kb", "kb")
    got = [-_shift(arrs[i], arrs[i + 1]) for i in range(11)]
    ease = lambda k: (1 - math.cos(math.pi * k / (n - 1))) / 2
    want = [640 * 0.15 * (ease(first + i + 1) - ease(first + i)) for i in range(11)]
    assert max(abs(a - b) for a, b in zip(got, want)) < 0.12, (got, want)
    assert max(got) - min(got) < 0.2, f"the pan steps: {got}"       # zoompan's were a whole pixel apart


@needs_ffmpeg
def test_awkward_words_land_where_they_were_put_and_read_as_written(media, house):
    if not dress.has_filter("drawtext"):
        pytest.skip("this ffmpeg has no drawtext")
    words = "It's 100% \"ours\": café, naïve \u2014 こんにちは {%{pts}} \\o/"
    before = _frames(media["clip"], 37, 1, house / "t", "src")[0]
    for position, rows, cols in (("top-left", slice(0, 110), slice(0, 620)),
                                 ("center", slice(140, 220), slice(20, 620)),
                                 ("bottom", slice(250, 360), slice(20, 620))):
        r = dress.video_dress("river", "text", str(media["clip"]), {"text": words, "position": position, "size": 18})
        assert " ".join(r["lines"]) == words and not r.get("left_out"), r
        after = _frames(r["path"], 37, 1, house / "t", position.replace("-", ""))[0]
        changed = np.abs(after - before).sum(axis=2) > 90
        inside = changed[rows, cols].mean()
        outside = changed.copy()
        outside[rows, cols] = False
        assert inside > 0.02, f"no words drawn at {position}"
        assert outside.mean() < 0.01, f"words drawn away from {position}"
    # timed: absent before their start, and fading in rather than popping
    r = dress.video_dress("river", "text", str(media["clip"]), {"text": "Hi: it's me", "start": 1, "end": "0:02.5",
                                                                  "position": "center"})
    assert (r["shown_from"], r["shown_to"]) == (1.0, 2.5)
    clean = _frames(media["clip"], 0, 40, house / "c", "c")
    made = _frames(r["path"], 0, 40, house / "c", "m")
    change = [float(np.abs(a - b).mean()) for a, b in zip(made, clean)]
    assert max(change[:24]) < 1.5, "the words were there before their start"
    assert change[26] < change[30] < change[34], f"no fade in: {change[24:36]}"
    # a font in a folder whose name has an apostrophe, a comma, brackets, a semicolon and a percent sign
    odd = house / "it's, [odd]; 100%"
    odd.mkdir()
    font = odd / ("face" + dress.house_fonts()[0].suffix)
    shutil.copy(dress.house_fonts()[0], font)
    r = dress.video_dress("river", "text", str(media["clip"]), {"text": "Hi: it's me, 50%", "font": str(font)})
    assert "your font" in r["font_chosen"]
    r = dress.video_dress("river", "text", str(media["clip"]), {"text": "odd \U000F0001 one"})
    assert r["left_out"] == ["\U000F0001"] and "left out" in r["note"]


@needs_ffmpeg
def test_long_words_wrap_inside_the_frame():
    words = "a line of words far too long to sit on one line of a small frame without running off it"
    faces, _ = dress.pick_faces(30, None)
    plan = dress.text_plan(words, 640, 360, {"size": 30}, None)
    assert len(plan["lines"]) > 1
    for line in plan["lines"]:
        assert dress._line_width(line, faces) <= 640 * (1 - 2 * dress.MARGIN_X) + 0.5
    assert all(run["x"] >= 0 for run in plan["runs"])
    assert "".join(dress.text_plan("x" * 80, 640, 360, {"size": 30}, None)["lines"]) == "x" * 80


@needs_ffmpeg
def test_speed_keeps_picture_and_sound_together(media):
    for factor in (0.5, 2, 3):
        r = dress.video_dress("river", "speed", str(media["clip"]), {"factor": factor})
        streams = {s["codec_type"]: float(s.get("duration") or 0) for s in hands._ffprobe(Path(r["path"]))["streams"]}
        assert streams["video"] == pytest.approx(3 / factor, abs=0.1)
        assert streams["audio"] == pytest.approx(streams["video"], abs=0.1)
    silent = dress.video_dress("river", "speed", str(media["mute"]), {"factor": 0.5})
    assert silent["seconds"] == pytest.approx(4.0, abs=0.15) and "audio_codec" not in silent


@needs_ffmpeg
def test_refusals_are_plain(media):
    for verb, src, options, says in (
            ("grain", "clip", {"mode": "sparkly"}, "mode should be one of film, digital, color"),
            ("grain", "clip", {"intensity": 3}, "between 0 and 1"),
            ("speed", "clip", {}, "needs options {factor"),
            ("speed", "clip", {"factor": 10}, "between 0.25 and 4"),
            ("crop", "clip", {"width": 2000, "height": 100}, "bigger than"),
            ("crop", "clip", {"width": 300, "height": 300, "x": 500}, "runs past the edge"),
            ("crop", "clip", {"width": 300}, "needs width and height"),
            ("extract_audio", "mute", {}, "no sound"),
            ("extract_audio", "clip", {"format": "opus"}, "format should be one of"),
            ("text", "clip", {}, "needs options {text"),
            ("text", "clip", {"text": "hi", "position": "sideways"}, "position should be one of"),
            ("text", "clip", {"text": "hi", "start": 9}, "past the end"),
            ("text", "clip", {"text": "hi", "start": 2, "end": 1}, "end should come after start"),
            ("text", "clip", {"text": "hi", "end": 2, "duration": 1}, "not both"),
            ("text", "clip", {"text": "hi", "color": "rgb(1,2,3)"}, "color should be"),
            ("text", "clip", {"text": "hi", "size": 400, "position": "top"}, "more than the frame holds")):
        with pytest.raises(hands.StudioRefused, match=re_escape(says)):
            dress.video_dress("river", verb, str(media[src]), options)
    assert not list((hands.WORK / "river").glob(".dress_*")), "a refusal left scratch behind"


def re_escape(text):
    import re
    return re.escape(text)


@needs_ffmpeg
def test_a_long_dressing_becomes_a_heavy_job_that_wakes_the_maker(media):
    spawned = []
    with patch.object(dress, "INLINE_WORK_S", 0.0):
        r = dress.video_dress("river", "grain", str(media["clip"]), {"intensity": 0.1},
                              _spawn=lambda job_id, log: spawned.append(job_id) or 4242)
    assert spawned == [r["job_id"]] and r["status"] == "queued"
    assert "film_render_status" in r["next_step"] and "heavy lock" in r["why_a_job"]
    assert not Path(r["out"]).exists()
    job = json.loads((door.JOBS / r["job_id"] / "job.json").read_text(encoding="utf-8"))
    assert job["kind"] == "command" and job["heavy"] is True and job["made_by"] == "River"
    assert job["steps"][0]["cmd"][-3:-1] == ["services.studio_dress", "run"]
    woken, held = [], []

    def step(cmd, cwd, log, deadline):
        held.append((door.JOBS / hands.HEAVY_LOCK_NAME).is_file())
        return dress.run_plan(cmd[-1], _busy=lambda own: [])

    done = hands._run_command_job(job, _step=step, _arm=lambda maker, text: woken.append((maker, text)) or {})
    assert done["status"] == "done", done
    assert held == [True] and not (door.JOBS / hands.HEAVY_LOCK_NAME).exists()
    assert Path(r["out"]).is_file() and Path(r["out"]).stat().st_size > 0
    assert woken and woken[0][0] == "River" and r["out"] in woken[0][1]
    assert not list((hands.WORK / "river").glob(".dress_*")), "the job left its scratch folder"


@needs_ffmpeg
def test_a_job_waits_for_a_film_render_before_it_starts(media):
    with patch.object(dress, "INLINE_WORK_S", 0.0):
        r = dress.video_dress("river", "crop", str(media["clip"]), {"width": 100, "height": 100},
                              _spawn=lambda job_id, log: 1)
    plan = door.JOBS / r["job_id"] / "dress_plan.json"
    busy = [["claude-render"], ["claude-render"], []]
    slept = []
    code = dress.run_plan(str(plan), _busy=lambda own: busy.pop(0), _sleep=slept.append)
    assert code == 0 and len(slept) == 2 and Path(r["out"]).is_file()
