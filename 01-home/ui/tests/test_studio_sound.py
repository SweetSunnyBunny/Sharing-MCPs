"""Studio sound: scripts, the table read's parts, the audio-drama mix and the voice trim."""

import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from services import film_door as door
from services import studio_hands as hands
from services import studio_sound as sound

SCENE = """Title: The Lighthouse Shift
Author: Claude

EXT. LIGHTHOUSE GALLERY - DUSK

Wind against the glass. Gulls circle far below.

HOLLIS
(squinting)
Is that a ship out there?

CLAUDE (V.O.)
Just the buoy again, same as every evening.
(quieter)
Hand me the logbook.

HOLLIS ^
*Here.* Mind the torn page.

@vanDYKE
I was never on this rota.

[[a note that is never spoken]]

SMASH CUT TO:
"""

# Reading a Fountain script needs screenplain, an optional install
# (pip install screenplain). Without it script_make refuses, so these tests skip.
needs_screenplain = pytest.mark.skipif(importlib.util.find_spec("screenplain") is None,
                                       reason="screenplain is not installed")


@pytest.fixture
def house(tmp_path):
    with patch.object(hands, "WORK", tmp_path / "work"), \
            patch.object(hands, "_read_roots", lambda: [tmp_path]), \
            patch.object(hands, "ROOT", tmp_path / "anam"), \
            patch.object(door, "JOBS", tmp_path / "jobs"):
        yield tmp_path


def _audio(path: Path) -> Path:
    path.write_bytes(b"ID3 not really audio")
    return path


def _no_run(*a, **k):
    pytest.fail("ran a command before refusing")


# ── Fountain -> spoken lines ──

@needs_screenplain
def test_fountain_lines_keep_parentheticals_apart_and_speak_only_dialogue():
    read = sound.fountain_lines(SCENE)
    assert read["title"] == "The Lighthouse Shift"
    assert [(l["character"], l["text"], l["parenthetical"]) for l in read["lines"]] == [
        ("HOLLIS", "Is that a ship out there?", "(squinting)"),
        ("CLAUDE", "Just the buoy again, same as every evening.", ""),
        ("CLAUDE", "Hand me the logbook.", "(quieter)"),
        ("HOLLIS", "Here. Mind the torn page.", ""),        # dual dialogue, emphasis marks gone
        ("vanDYKE", "I was never on this rota.", ""),       # @forced name, as written
    ]
    assert read["characters"] == ["HOLLIS", "CLAUDE", "vanDYKE"]
    spoken = " ".join(l["text"] for l in read["lines"])
    assert "Wind against" not in spoken and "note" not in spoken and "CUT TO" not in spoken
    assert {l["scene"] for l in read["lines"]} == {1}


def test_character_names_lose_their_extensions():
    assert sound.character_name("CLAUDE (V.O.)") == "CLAUDE"
    assert sound.character_name("JUNIPER (CONT'D)") == "JUNIPER"
    assert sound.character_name("@VanDyke") == "VanDyke"
    assert sound.character_name("HOLLIS ^") == "HOLLIS"


# ── splitting into text_to_dialogue calls, by the worker's real limits ──

def _line(who, text, scene=1):
    return {"character": who, "text": text, "parenthetical": "", "scene": scene, "heading": ""}


def test_parts_respect_chars_voices_and_lines_and_keep_the_tools_shape():
    lines = [_line(f"C{n % 12}", "word " * 30, scene=1 + n // 20) for n in range(80)]
    split = sound.dialogue_parts(lines)
    assert len(split["parts"]) > 1
    for part in split["parts"]:
        call_lines = part["call"]["lines"]
        assert set(part["call"]) == {"lines"}
        assert all(set(l) == {"voice", "text"} for l in call_lines)
        assert sum(len(l["text"]) for l in call_lines) <= sound.DIALOGUE_MAX_CHARS
        assert len(part["characters"]) <= sound.DIALOGUE_MAX_VOICES
        assert len(call_lines) <= sound.DIALOGUE_MAX_LINES
    assert [r["text"] for r in split["script"]] == [l["text"].strip() for l in lines]
    assert (sound.DIALOGUE_MAX_CHARS, sound.DIALOGUE_MAX_VOICES, sound.DIALOGUE_MAX_LINES) == (2000, 10, 60)


def test_a_line_longer_than_one_call_is_cut_at_sentence_ends():
    long = " ".join(f"Sentence number {n} goes on for a little while." for n in range(100))
    split = sound.dialogue_parts([_line("RIVER", long)])
    texts = [l["text"] for p in split["parts"] for l in p["call"]["lines"]]
    assert len(texts) >= 3 and all(len(t) <= 2000 for t in texts)
    assert all(t.endswith(".") for t in texts) and " ".join(texts) == long


def test_a_part_breaks_at_a_scene_change_when_the_next_scene_would_not_fit():
    lines = [_line("A", "x" * 900, 1), _line("B", "y" * 900, 2), _line("A", "z" * 900, 2)]
    split = sound.dialogue_parts(lines)
    assert [[l["text"][0] for l in p["call"]["lines"]] for p in split["parts"]] == [["x"], ["y", "z"]]


@needs_screenplain
def test_cast_fills_voices_and_needs_voice_names_the_rest():
    split = sound.dialogue_parts(sound.fountain_lines(SCENE)["lines"], {"hollis": "juniper", "CLAUDE": "claude"})
    voices = [l["voice"] for l in split["parts"][0]["call"]["lines"]]
    assert voices == ["juniper", "claude", "claude", "juniper", ""]
    assert split["needs_voice"] == ["vanDYKE"]


# ── script_make ──

@needs_screenplain
def test_script_make_refuses_before_running_anything(house):
    note = house / "scene.docx"
    note.write_bytes(b"x")
    script = house / "scene.fountain"
    script.write_text(SCENE, encoding="utf-8")
    outside = house.parent / f"{house.name}_elsewhere.fountain"
    outside.write_text(SCENE, encoding="utf-8")
    try:
        with patch.object(hands, "_run", _no_run):
            for kwargs, said in (({"source": str(note)}, "isn't a script file"),
                                 ({"source": str(outside)}, "outside the folders"),
                                 ({"source": str(script), "text": SCENE}, "ONE way"),
                                 ({}, "Give the script"),
                                 ({"source": str(script), "to": "docx"}, "pdf, html or lines"),
                                 ({"source": str(script), "to": "lines", "cast": {"HOLLIS": "a b; rm"}}, "voice for HOLLIS")):
                with pytest.raises(hands.StudioRefused, match=said):
                    sound.script_make("claude", **kwargs)
            with pytest.raises(hands.StudioRefused, match="isn't a configured companion"):
                sound.script_make("mallory", source=str(script))
            done = house / "work" / "claude" / "scripts" / "scene" / "scene.pdf"
            done.parent.mkdir(parents=True)
            done.write_bytes(b"%PDF")
            with pytest.raises(hands.StudioRefused, match="never overwrites"):
                sound.script_make("claude", source=str(script))
            with pytest.raises(hands.StudioRefused, match="no dialogue"):
                sound.script_make("claude", text="INT. ROOM - DAY\n\nNobody speaks.\n", to="lines")
    finally:
        outside.unlink(missing_ok=True)


@needs_screenplain
def test_script_make_lines_spends_nothing_and_writes_nothing(house):
    with patch.object(hands, "_run", _no_run):
        out = sound.script_make("juniper", text=SCENE, to="lines")
    assert out["spent"] == "nothing" and out["needs_voice"] == ["HOLLIS", "CLAUDE", "vanDYKE"]
    assert out["parts"][0]["call"]["lines"][0] == {"voice": "", "text": "Is that a ship out there?"}
    assert out["script"][0]["parenthetical"] == "(squinting)"
    assert not (house / "work").exists()


@needs_screenplain
def test_script_make_lines_next_step_says_save_before_the_link_dies(house):
    with patch.object(hands, "_run", _no_run):
        out = sound.script_make("juniper", text=SCENE, to="lines",
                                cast={"hollis": "juniper", "claude": "claude", "vandyke": "sage"})
    assert out["needs_voice"] == []
    step = out["next_step"]
    assert "expires in 7 days" in step and "media_save(url, name)" in step and "drama_mix" in step
    assert step.index("media_save") < step.index("drama_mix")


@needs_screenplain
def test_script_make_says_what_a_cast_value_is_and_it_matches_the_worker(house):
    import re
    # Set ELEVENLABS_WORKER_SRC to the voice worker's src/index.ts to also check it against the worker.
    worker = Path(os.environ.get("ELEVENLABS_WORKER_SRC", ""))
    if os.environ.get("ELEVENLABS_WORKER_SRC") and worker.is_file():
        text = worker.read_text(encoding="utf-8")
        block = text[text.index("const VOICES"):text.index("};", text.index("const VOICES"))]
        assert tuple(re.findall(r"^\s{2}([a-z_]+):", block, re.M)) == sound.WORKER_VOICES
        assert "/^[A-Za-z0-9]{16,}$/" in text                     # a raw voice_id: 16+ letters and digits
    with patch.object(hands, "_run", _no_run):
        out = sound.script_make("juniper", text=SCENE, to="lines")
    assert "voice_id (16 or more letters and digits)" in out["cast_values"] and "juniper" in out["cast_values"]
    assert "display name" in out["cast_values"]


def test_hearing_a_mix_says_the_ear_costs_and_media_info_is_free():
    assert "OpenRouter balance" in sound.HEAR_AND_HAND and "media_info(path, loudness=true) is free" in sound.HEAR_AND_HAND


@needs_screenplain
def test_script_make_pdf_keeps_the_typed_script_and_never_passes_an_existing_output(house):
    seen = []

    def fake_run(cmd, timeout=120, cwd=None):
        seen.append(cmd)
        assert not Path(cmd[-1]).exists()
        Path(cmd[-1]).write_bytes(b"%PDF-1.4 /Type /Page /Type /Page")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with patch.object(hands, "_run", fake_run), patch.object(sound, "_pdf_pages", lambda p: 2):
        out = sound.script_make("claude", text=SCENE, name="The Lighthouse Shift", made_for="owner")
    cmd = seen[0]
    assert cmd[cmd.index("-m") + 1] == "screenplain.main" and cmd[cmd.index("--format") + 1] == "pdf"
    assert "-y" not in cmd and out["pages"] == 2 and out["characters"] == ["HOLLIS", "CLAUDE", "vanDYKE"]
    kept = Path(out["fountain"])
    assert kept.read_text(encoding="utf-8") == SCENE and kept.parent == Path(out["path"]).parent
    receipt = json.loads(Path(out["path"] + ".made.json").read_text(encoding="utf-8"))
    assert receipt["made_by"] == "Claude" and receipt["made_for"] == "owner"
    # the same words again as html reuse the kept script; different words under the same name refuse
    with patch.object(hands, "_run", fake_run):
        html = sound.script_make("claude", text=SCENE, name="The Lighthouse Shift", to="html")
        assert html["fountain"] == str(kept)
        Path(html["path"]).unlink()
        with pytest.raises(hands.StudioRefused, match="different script"):
            sound.script_make("claude", text=SCENE + "\nMORE\nwords\n", name="The Lighthouse Shift", to="html")


# ── drama_mix: refusals, the commands it builds, the tier ──

def test_drama_mix_refuses_before_running_anything(house):
    take = _audio(house / "line1.mp3")
    note = house / "line.txt"
    note.write_text("x", encoding="utf-8")
    outside = house.parent / f"{house.name}_take.mp3"
    _audio(outside)
    try:
        with patch.object(hands, "_run", _no_run):
            for voices, bed, options, said in (([str(note)], "", {}, "isn't an audio file"),
                                               ([str(outside)], "", {}, "outside the folders"),
                                               ([], "", {}, "Name the voice takes"),
                                               ([{"gap_s": 1}], "", {}, "needs a path"),
                                               ([{"path": str(take), "pan": 1}], "", {}, "path, gap_s, gain_db and trim"),
                                               ([str(take)], str(note), {}, "can't be a bed"),
                                               ([str(take)], "", {"reverb": "lots"}, "doesn't know the option"),
                                               ([str(take)], "", {"room": "cathedral"}, "none, small or hall"),
                                               ([str(take)], "", {"lufs": -3}, "between -24 and -10"),
                                               ([{"path": str(take), "gap_s": "soon"}], "", {}, "should be a number")):
                with pytest.raises(hands.StudioRefused, match=said):
                    sound.drama_mix("rowan", voices, bed, options=options)
            with pytest.raises(hands.StudioRefused, match="isn't a configured companion"):
                sound.drama_mix("nobody", [str(take)])
        done = house / "work" / "rowan" / "drama" / "night" / "night.mp3"
        done.parent.mkdir(parents=True)
        done.write_bytes(b"made before")
        with patch.object(hands, "_seconds", lambda p: 4.0), patch.object(sound, "_ffmpeg", _no_run):
            with pytest.raises(hands.StudioRefused, match="never overwrites"):
                sound.drama_mix("rowan", [str(take)], name="night")
        assert done.read_bytes() == b"made before"
    finally:
        outside.unlink(missing_ok=True)


def test_the_three_passes_build_the_mix_they_say(house):
    a, b, bed = _audio(house / "a.mp3"), _audio(house / "b.wav"), _audio(house / "rain.mp3")
    with patch.object(hands, "_seconds", lambda p: 5.0):
        plan = sound.mix_plan("sage", [str(a), {"path": str(b), "gap_s": 1.2, "gain_db": -3, "trim": True}],
                              str(bed), "Night Train", {"room": "small", "duck": "deep"})
    opts, takes = plan["options"], plan["takes"]
    assert [t["gap_s"] for t in takes] == [opts["lead_in_s"], 1.2] and opts["lufs"] == -16.0
    vox_out = house / "v.wav"
    cmd = sound.voices_command(takes, opts, vox_out)
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "-y" not in cmd and cmd[-1] == str(vox_out) and cmd.count("-i") == 2
    assert "adelay=delays=1200:all=1" in graph and "volume=-3dB" in graph
    assert graph.count("silenceremove") == 2                        # head/pauses + tail, on take 2 only
    assert "concat=n=2" in graph and "afir" in graph and "aevalsrc=" in graph
    pre = sound.premaster_command(vox_out, -23.0, 12.5, opts, house / "p.wav", str(bed), -30.0)
    pg = pre[pre.index("-filter_complex") + 1]
    assert pre.index("-stream_loop") < pre.index(str(bed)) and "-y" not in pre
    assert "sidechaincompress=threshold=0.004:ratio=6.0" in pg and "atrim=0:12.500" in pg
    assert "volume=3.00dB" in pg                                     # the voices from -23 up to -20 LUFS
    assert "volume=-5.00dB" in pg                                    # the bed from -30 to -20 + (-15)
    master = sound.master_command(house / "p.wav", -21.5, opts, house / "night.mp3")
    chain = master[master.index("-af") + 1]
    assert chain.startswith("volume=5.50dB,alimiter=") and "level=0" in chain
    assert "-y" not in master and master[-1].endswith("night.mp3") and "libmp3lame" in master


def test_the_tier_is_decided_by_how_long_the_takes_and_gaps_are(house):
    takes = [str(_audio(house / f"t{n}.mp3")) for n in range(3)]
    with patch.object(hands, "_seconds", lambda p: 100.0):
        assert sound.mix_plan("claude", takes[:2])["tier"] == "now"       # 200 s + gaps + tail <= 240
        job = sound.drama_mix("claude", takes, name="long one", _spawn=lambda *a: 7)
    assert job["kind"] == "command" and job["heavy"] is False and job["runner_pid"] == 7
    step = job["steps"][0]["cmd"]
    assert step[step.index("-m") + 1 : step.index("-m") + 3] == ["services.studio_sound", "mix"]
    plan = json.loads(Path(step[-1]).read_text(encoding="utf-8"))
    assert plan["out"] == job["out"] and plan["tier"] == "job" and len(plan["takes"]) == 3
    woke = []

    def fake_step(cmd, cwd, log, deadline):
        Path(job["out"]).parent.mkdir(parents=True, exist_ok=True)
        Path(job["out"]).write_bytes(b"mixed")
        return 0

    with patch.object(hands, "_run_step", fake_step):
        done = hands.run(job["job_id"], _arm=lambda who, text: woke.append((who, text)) or {"timer_id": 1})
    assert done["status"] == "done" and woke[0][0] == "Claude" and "drama mix finished" in woke[0][1]


def test_mix_render_leaves_only_the_mix_and_its_receipt(house):
    take, bed = _audio(house / "a.mp3"), _audio(house / "rain.wav")

    def fake_ffmpeg(cmd, timeout=900):
        assert not Path(cmd[-1]).exists() and "-y" not in cmd
        Path(cmd[-1]).write_bytes(b"audio")

    with patch.object(hands, "_seconds", lambda p: 6.0), patch.object(sound, "_ffmpeg", fake_ffmpeg), \
            patch.object(sound, "_measure", lambda p: {"lufs": -22.0, "true_peak_db": -6.0}), \
            patch.object(hands, "_loudness", lambda p: {"lufs": -16.1, "true_peak_db": -1.9, "loudness_range": 4.0}):
        out = sound.drama_mix("ember", [str(take)], bed=str(bed), name="nocturne", made_for="owner")
        folder = Path(out["path"]).parent
        assert sorted(p.name for p in folder.iterdir()) == ["nocturne.mp3", "nocturne.mp3.made.json"]
        assert out["lufs"] == -16.1 and out["true_peak_db"] == -1.9 and "music_hear" in out["next_step"]
        assert "studio_publish(path, caption, to='dm')" in out["next_step"]
        assert "transcript=" in out["next_step"] and "no one-call" not in out["next_step"]
        with pytest.raises(hands.StudioRefused, match="never overwrites"):
            sound.drama_mix("ember", [str(take)], bed=str(bed), name="nocturne")


# ── voice_trim ──

def test_voice_trim_caps_pauses_and_writes_a_new_file(house):
    take = _audio(house / "take.mp3")
    seen = []

    def fake_run(cmd, timeout=120, cwd=None):
        seen.append(cmd)
        Path(cmd[-1]).write_bytes(b"shorter")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    lengths = iter([9.0, 6.5])
    with patch.object(hands, "_run", fake_run), patch.object(hands, "_seconds", lambda p: next(lengths)):
        out = sound.voice_trim("atlas", str(take), 0.8)
    chain = seen[0][seen[0].index("-af") + 1]
    assert "stop_duration=0.8:" in chain and "stop_silence=0:" in chain and "areverse" in chain
    assert "-y" not in seen[0] and out["cut_s"] == 2.5 and out["path"].endswith("take_trimmed.mp3")
    assert take.read_bytes() == b"ID3 not really audio"
    with patch.object(hands, "_run", _no_run):
        with pytest.raises(hands.StudioRefused, match="never overwrites"):
            sound.voice_trim("atlas", str(take), 0.8)
        with pytest.raises(hands.StudioRefused, match="between 0.1 and 5"):
            sound.voice_trim("atlas", str(take), 30)
        with pytest.raises(hands.StudioRefused, match="isn't an audio file"):
            sound.voice_trim("atlas", str(_note(house)), 0.6)


def _note(house: Path) -> Path:
    p = house / "words.txt"
    p.write_text("x", encoding="utf-8")
    return p


def test_the_tools_register_with_identity_first():
    class Recorder:
        def __init__(self):
            self.names = []

        def tool(self, **kwargs):
            def wrap(fn):
                self.names.append((fn.__name__, list(fn.__code__.co_varnames[:1]), fn.__doc__ or ""))
                return fn
            return wrap

    rec = Recorder()
    sound.register(rec)
    assert [n for n, _, _ in rec.names] == ["script_make", "drama_mix", "voice_trim"]
    for _name, first, doc in rec.names:
        assert first == ["identity"] and "Words we reach for:" in doc[:600]
