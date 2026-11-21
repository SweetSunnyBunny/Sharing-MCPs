"""A still becomes a camera shot. No DepthFlow runs here: the runner is faked.
The beat lines are shaped like a hand-written beat map; the key frames are made-up pictures at
1600 x 903."""

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from services import film_door as door
from services import studio_depth as depth
from services import studio_hands as hands

BEATS = """0:00 - 0:09 drift over the lantern stalls to Juniper at the noodle cart
0:10 - 0:19 drift from Juniper to a crowd under paper lanterns
0:20 - 0:31 push toward one blue lantern, high up and swaying.
0:32 - 0:40 Juniper lifts a bowl and the lantern disappears behind it
0:41 - 0:50 steam curls up past the bowl
0:51 - 1:02 Juniper close up, singing “One more night…one more round, one more night in town.”
1:03 - 1:39 a very long beat
"""
FRAMES = ("01_0-00_stalls_to_juniper.png", "03_0-20_blue_lantern_high.png",
          "04_0-32_bowl_hides_lantern.png", "05_0-41_steam_rises.png",
          "06_0-51_CHORUS_juniper_sings.png", "07_0-57_CHORUS_lantern_glow.png", "08_1-03_long.png")
SECRETS = {"FAKE_API_KEY": "sk-plant-1", "ANTHROPIC_API_KEY": "sk-plant-2", "OPENAI_API_KEY": "sk-plant-3",
           "HF_TOKEN": "hf-plant-4", "GITHUB_TOKEN": "gh-plant-5", "DB_PASSWORD": "pw-plant-6",
           "ANAM_API_KEY": "anam-plant-7", "SOME_SECRET": "plant-8", "DISCORD_BOT_SECRET": "plant-9",
           "ELEVENLABS_KEY": "plant-10"}


def _picture(path: Path, size=(1600, 903), seed=0):
    Image.new("RGB", size, (40 + seed, 60, 90)).save(path)
    return path


@pytest.fixture
def house(tmp_path):
    videos = tmp_path / "Videos"
    folder = videos / "Night_Market"
    (folder / "key_frames").mkdir(parents=True)
    (folder / "beat_map.md").write_text(BEATS, encoding="utf-8")
    for i, name in enumerate(FRAMES):
        _picture(folder / "key_frames" / name, seed=i)
    venv = tmp_path / "venv"
    (venv / "Scripts").mkdir(parents=True)
    (venv / "Scripts" / "python.exe").write_bytes(b"")
    weights = venv / "_cache" / "hf" / "snapshot"
    weights.mkdir(parents=True)
    (weights / "model.safetensors").write_bytes(b"w")
    (weights / "config.json").write_text("{}", encoding="utf-8")
    music = tmp_path / "Music"
    music.mkdir()
    with patch.object(hands, "SONG_FOLDERS", videos), patch.object(hands, "MUSIC_HOME", music), \
            patch.object(hands, "PACK_SONGS", tmp_path / "PackSongs"), \
            patch.object(hands, "PACK_LYRICS_DIR", tmp_path / "Shelf"), patch.object(hands, "SONGS", tmp_path / "songs"), \
            patch.object(hands, "WORK", tmp_path / "work"), patch.object(hands, "_read_roots", lambda: [tmp_path]), \
            patch.object(door, "STUDIO", tmp_path / "studio"), patch.object(door, "JOBS", tmp_path / "jobs"), \
            patch.object(depth, "VENV", venv), patch.object(depth, "VENV_PY", venv / "Scripts" / "python.exe"), \
            patch.object(depth, "CACHE", venv / "_cache"), patch.object(depth, "WEIGHTS", weights), \
            patch.object(depth, "FILMS", tmp_path / "films"), patch.object(depth, "VIDEOS", videos):
        yield tmp_path


def _spawn(job_id, log):
    return 4242


def _snapshot(folder: Path):
    return {str(p): (p.stat().st_size, p.stat().st_mtime_ns) for p in folder.rglob("*")}


def _job(job_id):
    return json.loads((door.JOBS / job_id / "job.json").read_text(encoding="utf-8"))


# ── two ways in ────────────────────────────────────────────────────────────

def test_a_picture_and_seconds_queue_one_heavy_house_job(house):
    pic = _picture(house / "painting.png")
    out = depth.shot_from_still("claude", picture=str(pic), move="push_in", seconds=6, _spawn=_spawn)
    assert out["ok"] and out["status"] == "queued" and out["seconds"] == 6
    clip = Path(out["clip"])
    assert clip.parent == house / "work" / "claude" / "shots" / "painting"
    assert clip.name == "claude_painting_push_in.mp4" and not clip.exists()
    assert Path(out["record"]).is_file()                  # reserved, so the next one takes _2
    assert out["depth_map"].endswith("claude_painting_push_in_depth.png")
    assert out["look_hint"] == f"film_look(what='{clip}')"
    job = _job(out["job_id"])
    assert job["kind"] == "command" and job["heavy"] is True and job["out"] == str(clip)
    assert job["steps"][0]["cmd"][-3:-1] == ["services.studio_depth", "run"]
    assert "stays in the house" in out["lands"]


def test_a_beat_takes_its_one_key_frame_and_its_length_and_never_touches_the_song_folder(house):
    folder = house / "Videos" / "Night_Market"
    before = _snapshot(folder)
    out = depth.shot_from_still("claude", song="Night Market", beat=3, move="push_in", _spawn=_spawn)
    assert Path(out["picture"]).name == "03_0-20_blue_lantern_high.png"
    assert out["seconds"] == 11.0
    assert out["shot"] == {"clip": out["clip"], "start": 20.0, "end": 31.0}
    assert out["beat_words"] == "push toward one blue lantern, high up and swaying."
    assert out["beat"]["n"] == 3
    clip = Path(out["clip"])
    assert clip.parent == house / "films" / "hf-night-market-camera" / "out"
    assert clip.name == "claude_beat03_push_in.mp4"
    assert "Night_Market" in out["lands"] and "sweep" in out["lands"]
    assert (house / "films" / "hf-night-market-camera" / "README.md").is_file()
    assert _snapshot(folder) == before


def test_the_existing_sweep_rule_files_a_camera_clip_into_the_song_folder(house):
    from services import media_tidy
    out = depth.shot_from_still("claude", song="Night Market", beat=1, move="slide_right", _spawn=_spawn)
    clip = Path(out["clip"])
    songs = media_tidy.song_folders(house / "Videos")
    into = media_tidy.video_destination(clip, root=house / "Videos", finished_dir=None, songs=songs,
                                        records={}, films_dir=house / "films")
    assert into == house / "Videos" / "Night_Market"
    rendering = Path(depth.plan_shot("claude", song="Night Market", beat=1, move="slide_right")["rendering"])
    assert rendering.name.startswith(".")                 # the sweep skips dot-names: no half-made clip


def test_a_beat_with_no_key_frame_says_so_and_several_are_listed_for_picking(house):
    with pytest.raises(hands.StudioRefused, match="Beat 2 .*no key frame"):
        depth.shot_from_still("claude", song="Night Market", beat=2, _spawn=_spawn)
    with pytest.raises(hands.StudioRefused) as exc:
        depth.shot_from_still("claude", song="Night Market", beat=6, _spawn=_spawn)
    said = str(exc.value)
    assert "2 key frames" in said and "06_0-51_CHORUS_juniper_sings.png" in said and "07_0-57_CHORUS" in said
    out = depth.shot_from_still("claude", song="Night Market", beat=6, picture="06_0-51_CHORUS_juniper_sings.png",
                                move="orbit", shape="vertical", focus="0.6", _spawn=_spawn)
    assert Path(out["picture"]).name == "06_0-51_CHORUS_juniper_sings.png"
    assert out["shot"]["start"] == 51.0 and out["shot"]["end"] == 62.0
    assert "loops seamlessly" in out["loops"]


def test_other_refusals_about_the_way_in(house):
    with pytest.raises(hands.StudioRefused, match="seconds="):
        depth.shot_from_still("claude", picture=str(_picture(house / "p.png")), _spawn=_spawn)
    with pytest.raises(hands.StudioRefused, match="needs song"):
        depth.shot_from_still("claude", beat=3, _spawn=_spawn)
    with pytest.raises(hands.StudioRefused, match="no beat 40"):
        depth.shot_from_still("claude", song="Night Market", beat=40, _spawn=_spawn)
    with pytest.raises(hands.StudioRefused, match="36 s long"):
        depth.shot_from_still("claude", song="Night Market", beat=7, _spawn=_spawn)
    out = depth.shot_from_still("claude", song="Night Market", beat=7, seconds=12, _spawn=_spawn)
    assert out["shot"] == {"clip": out["clip"], "start": 63.0, "end": 75.0}
    assert any("backdrop" in n for n in out["notes"])
    with pytest.raises(hands.StudioRefused, match="isn't a still"):
        gif = house / "a.gif"
        Image.new("RGB", (800, 800)).save(gif)
        depth.shot_from_still("claude", picture=str(gif), seconds=3, _spawn=_spawn)
    with pytest.raises(hands.StudioRefused, match="at least 256"):
        depth.shot_from_still("claude", picture=str(_picture(house / "tiny.png", (200, 120))), seconds=3,
                              _spawn=_spawn)


# ── the words ──────────────────────────────────────────────────────────────

def test_every_move_word_and_its_forgiving_forms():
    for move in depth.STILL_MOVES:
        assert depth.check_move(move) == move
        assert depth.check_move(move.upper()) == move
        assert depth.check_move(" " + move.replace("_", " ").title() + " ") == move
        assert depth.check_move(move.replace("_", "-")) == move
        assert depth.check_move(move.replace("_", "")) == move
    assert depth.check_move("") == "push_in"
    with pytest.raises(hands.StudioRefused, match="push_in, pull_back"):
        depth.check_move("zoom")


def test_strength_and_seconds_refusals_say_why():
    assert depth.check_strength(1) == 1.0 and depth.check_strength("2") == 2.0 and depth.check_strength(0.5) == 0.5
    with pytest.raises(hands.StudioRefused, match="soft.*smears"):
        depth.check_strength(2.5)
    with pytest.raises(hands.StudioRefused, match="barely show"):
        depth.check_strength(0.3)
    with pytest.raises(hands.StudioRefused, match="number"):
        depth.check_strength("lots")
    assert depth._seconds_given(0) == 0.0 and depth._seconds_given(30) == 30.0
    with pytest.raises(hands.StudioRefused, match="over the 30 s"):
        depth._seconds_given(30.5)
    with pytest.raises(hands.StudioRefused, match="below 0"):
        depth._seconds_given(-2)


def test_shape_and_focus_crops_for_1600_by_903_key_frames():
    W, H = 1600, 903
    assert depth.crop_box(W, H, 1920, 1080, 0.5, 0.5) == (0, 2, 1600, 900)
    assert depth.crop_box(W, H, 1080, 1920, 0.5, 0.5) == (546, 0, 508, 903)       # centre
    assert depth.crop_box(W, H, 1080, 1920, 0.0, 0.5) == (0, 0, 508, 903)         # left
    assert depth.crop_box(W, H, 1080, 1920, 1.0, 0.5) == (1092, 0, 508, 903)      # right
    assert depth.crop_box(W, H, 1080, 1920, 0.6, 0.5) == (655, 0, 508, 903)       # 0.6 across
    assert depth.crop_box(W, H, 1080, 1080, 0.5, 0.5) == (348, 0, 903, 903)       # square
    assert depth.crop_box(903, 1600, 1920, 1080, 0.5, 0.0) == (0, 0, 903, 508)    # a tall picture, top
    assert depth.crop_box(903, 1600, 1920, 1080, 0.5, 1.0) == (0, 1092, 903, 508)
    assert depth.check_focus("") == (0.5, 0.5, "centre")
    assert depth.check_focus("Top-Left")[:2] == (0.0, 0.0)
    assert depth.check_focus("left top")[:2] == (0.0, 0.0)
    assert depth.check_focus("right")[:2] == (1.0, 0.5)
    assert depth.check_focus("60%")[:2] == (0.6, 0.6)
    assert depth.check_focus("0.25")[:2] == (0.25, 0.25)
    for bad in ("left right", "sideways", "1.5"):
        with pytest.raises(hands.StudioRefused):
            depth.check_focus(bad)


def test_the_reply_says_what_crop_was_used_and_warns_about_upscaling(house):
    pic = _picture(house / "frame.png")
    out = depth.shot_from_still("claude", picture=str(pic), seconds=5, shape="vertical", focus="right",
                                _spawn=_spawn)
    assert out["crop"] == [1092, 0, 508, 903] and out["focus_used"] == "right"
    assert any("upscaled 2.13x" in w and "softer" in w for w in out["warnings"])
    assert any("x=1092" in n for n in out["notes"])
    land = depth.shot_from_still("claude", picture=str(pic), seconds=5, focus="top", _spawn=_spawn)
    assert any("upscaled 1.20x" in w for w in land["warnings"])
    assert any("no room to move" in n for n in land["notes"])


def test_never_overwrite_a_second_shot_takes_the_next_name(house):
    a = depth.shot_from_still("claude", song="Night Market", beat=1, move="orbit", _spawn=_spawn)
    b = depth.shot_from_still("claude", song="Night Market", beat=1, move="orbit", strength=2, _spawn=_spawn)
    c = depth.shot_from_still("claude", song="Night Market", beat=1, move="breathe", _spawn=_spawn)
    assert Path(a["clip"]).name == "claude_beat01_orbit.mp4"
    assert Path(b["clip"]).name == "claude_beat01_orbit_2.mp4"
    assert Path(c["clip"]).name == "claude_beat01_breathe.mp4"
    v = depth.shot_from_still("claude", song="Night Market", beat=1, move="orbit", shape="vertical", _spawn=_spawn)
    assert Path(v["clip"]).name == "claude_beat01_orbit_vertical.mp4"


# ── the box ────────────────────────────────────────────────────────────────

def test_the_scrubbed_environment_holds_none_of_the_house_keys_and_is_offline(house):
    with patch.dict(os.environ, SECRETS):
        env = depth.depth_env()
    assert not set(SECRETS) & set(env)
    assert not any(v in " ".join(env.values()) for v in SECRETS.values())
    assert env["HF_HUB_OFFLINE"] == "1" and env["TRANSFORMERS_OFFLINE"] == "1"
    assert env["DEPTHFLOW_NETGUARD"] == "1" and env["HF_HUB_DISABLE_TELEMETRY"] == "1"
    assert env["HF_HOME"] == str(depth.CACHE / "hf") and env["WINDOW_BACKEND"] == "headless"
    assert set(env) <= {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "USERNAME", "APPDATA",
                        "LOCALAPPDATA", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "HF_HOME",
                        "HF_HUB_DISABLE_TELEMETRY", "HF_HUB_DISABLE_IMPLICIT_TOKEN", "HF_HUB_OFFLINE",
                        "TRANSFORMERS_OFFLINE", "WINDOW_BACKEND", "PYTHONUTF8", "DEPTHFLOW_NETGUARD"}
    cmd = depth.driver_command(Path("spec.json"))
    assert cmd[0] == str(depth.VENV_PY) and "-I" in cmd and cmd[cmd.index("-I") + 1] == str(depth.DRIVER)
    assert not any("shaderflow" in c or c.endswith("depthflow.exe") for c in cmd)


class FakeDriver:
    """Stands in for the venv's DepthFlow: writes the clip where the spec says, prints RESULT."""

    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def __call__(self, cmd, env, cwd, timeout):
        spec = json.loads(Path(cmd[-1]).read_text(encoding="utf-8"))
        self.calls.append({"cmd": cmd, "env": env, "cwd": cwd, "timeout": timeout, "spec": spec})
        if self.fail:
            Path(spec["out"]).write_bytes(b"half")
            return 1, "Traceback: shader compile failed\nRESULT {\"error\": true, \"net_attempts\": 0}"
        Path(spec["out"]).write_bytes(b"mp4")
        if not Path(spec["depth_png"]).exists():
            Path(spec["depth_png"]).write_bytes(b"png")
        return 0, "RESULT " + json.dumps({"net_attempts": 0, "render_s": 7.5, "depth_s": 0.5})


def _plan_file(job_id):
    return door.JOBS / job_id / "shots_plan.json"


def test_the_runner_uses_the_venv_the_box_and_the_clean_env_and_files_the_clip(house):
    out = depth.shot_from_still("claude", song="Night Market", beat=3, move="push_in", _spawn=_spawn)
    fake = FakeDriver()
    with patch.dict(os.environ, SECRETS):
        code = depth.run_plan(str(_plan_file(out["job_id"])), _driver=fake, _busy=lambda own: [])
    assert code == 0
    call = fake.calls[0]
    assert call["cmd"][0] == str(depth.VENV_PY) and "-I" in call["cmd"]
    assert call["cwd"] == str(depth.CACHE)
    assert not set(SECRETS) & set(call["env"]) and call["env"]["HF_HUB_OFFLINE"] == "1"
    spec = call["spec"]
    assert spec["image"].endswith("03_0-20_blue_lantern_high.png") and spec["weights"] == str(depth.WEIGHTS)
    assert Path(spec["out"]).name.startswith(".") and spec["crop"] == [0, 2, 1600, 900]
    assert Path(out["clip"]).is_file() and not Path(spec["out"]).exists()
    record = json.loads(Path(out["record"]).read_text(encoding="utf-8"))
    assert record["status"] == "done" and record["result"]["net_attempts"] == 0


def test_the_same_picture_reuses_its_depth_map_and_a_failure_leaves_nothing_half_made(house):
    a = depth.shot_from_still("claude", song="Night Market", beat=3, move="push_in", _spawn=_spawn)
    depth.run_plan(str(_plan_file(a["job_id"])), _driver=FakeDriver(), _busy=lambda own: [])
    b = depth.shot_from_still("claude", song="Night Market", beat=3, move="orbit", _spawn=_spawn)
    fake = FakeDriver()
    depth.run_plan(str(_plan_file(b["job_id"])), _driver=fake, _busy=lambda own: [])
    assert fake.calls[0]["spec"]["depth_from"] == a["depth_map"]
    c = depth.shot_from_still("claude", song="Night Market", beat=4, move="rise", _spawn=_spawn)
    assert depth.run_plan(str(_plan_file(c["job_id"])), _driver=FakeDriver(fail=True), _busy=lambda own: []) == 1
    assert not Path(c["clip"]).exists()
    assert not list(Path(c["clip"]).parent.glob(".*rendering*"))
    record = json.loads(Path(c["record"]).read_text(encoding="utf-8"))
    assert record["status"] == "failed" and "exited 1" in record["error"]


def test_the_heavy_lock_is_held_while_the_clips_render(house):
    out = depth.shot_from_still("claude", song="Night Market", beat=3, _spawn=_spawn)
    job = dict(_job(out["job_id"]), status="rendering")
    seen = []

    def step(cmd, cwd, log, deadline):
        seen.append((door.JOBS / hands.HEAVY_LOCK_NAME).is_file())
        assert cmd[-2:] == ["run", str(_plan_file(out["job_id"]))]
        Path(out["clip"]).write_bytes(b"mp4")
        return 0

    done = hands._run_command_job(job, _step=step, _arm=lambda maker, text: {"timer_id": 1})
    assert seen == [True] and done["status"] == "done"
    assert not (door.JOBS / hands.HEAVY_LOCK_NAME).exists()


def test_it_waits_for_a_film_render_before_starting(house):
    answers = [["claude-20261121000000-aaaa"], ["claude-20261121000000-aaaa"], []]
    sleeps = []
    depth._wait_for_renders("me", _sleep=sleeps.append, _busy=lambda own: answers.pop(0))
    assert sleeps == [15, 15] and answers == []
    jobs = door.JOBS
    for name, body in (("avery-20261121000000-0001", {"status": "rendering", "studio": "hyperframes"}),
                       ("avery-20261121000000-0002", {"status": "rendering", "studio": "hyperframes",
                                                       "kind": "command"}),
                       ("avery-20261121000000-0003", {"status": "done", "studio": "remotion"})):
        (jobs / name).mkdir(parents=True)
        (jobs / name / "job.json").write_text(json.dumps(body), encoding="utf-8")
        (jobs / name / "runner.pid").write_text(str(os.getpid()), encoding="ascii")
    assert depth._renders_running() == ["avery-20261121000000-0001"]


def test_a_missing_venv_or_missing_weights_is_refused_plainly_and_nothing_is_fetched(house):
    with patch.object(depth, "VENV_PY", house / "nowhere" / "python.exe"):
        with pytest.raises(hands.StudioRefused, match=r"nowhere.*Nothing was installed"):
            depth.shot_from_still("claude", song="Night Market", beat=3, _spawn=_spawn)
    with patch.object(depth, "WEIGHTS", house / "no_weights"):
        with pytest.raises(hands.StudioRefused, match=r"no_weights.*never fetches"):
            depth.shot_from_still("claude", song="Night Market", beat=3, _spawn=_spawn)
    assert not door.JOBS.exists() or not any(door.JOBS.glob("*/job.json"))


def test_the_box_refuses_a_dotenv_above_or_python_files_in_its_folder(house):
    depth.check_box()
    (depth.CACHE / "x.py").write_text("print(1)", encoding="utf-8")
    with pytest.raises(RuntimeError, match=r"\.py"):
        depth.check_box()
    (depth.CACHE / "x.py").unlink()
    (depth.VENV / ".env").write_text("KEY=1", encoding="utf-8")
    with pytest.raises(RuntimeError, match=r"\.env"):
        depth.check_box()


# ── every beat at once ─────────────────────────────────────────────────────

def test_shots_from_beats_makes_one_job_for_every_beat_with_exactly_one_key_frame(house):
    out = depth.shots_from_beats("claude", "Night Market", _spawn=_spawn)
    assert [c["beat"]["n"] for c in out["clips"]] == [1, 3, 4, 5]
    assert out["moves"] == {"1": "push_in", "3": "pull_back", "4": "slide_left", "5": "breathe"}
    why = {s["beat"]: s["why"] for s in out["skipped"]}
    assert why[2] == "no key frame yet" and "2 key frames" in why[6] and "over the 30 s" in why[7]
    assert out["shots"][1] == {"clip": out["clips"][1]["clip"], "start": 20.0, "end": 31.0}
    job = _job(out["job_id"])
    assert job["heavy"] is True and job["out"].endswith("made.json")
    again = depth.shots_from_beats("claude", "Night Market", moves="1 orbit, beat 4: Rise", _spawn=_spawn)
    assert again["moves"] == {"1": "orbit", "3": "pull_back", "4": "rise", "5": "breathe"}
    assert Path(again["clips"][1]["clip"]).name == "claude_beat03_pull_back_2.mp4"
    one = depth.shots_from_beats("claude", "Night Market", moves="sink", shape="square", _spawn=_spawn)
    assert set(one["moves"].values()) == {"sink"} and one["clips"][0]["size"] == [1080, 1080]


def test_shots_from_beats_runs_every_clip_and_writes_the_list(house):
    out = depth.shots_from_beats("claude", "Night Market", _spawn=_spawn)
    fake = FakeDriver()
    assert depth.run_plan(str(_plan_file(out["job_id"])), _driver=fake, _busy=lambda own: []) == 0
    assert len(fake.calls) == 4 and len({c["spec"]["out"] for c in fake.calls}) == 4
    made = json.loads(Path(_job(out["job_id"])["out"]).read_text(encoding="utf-8"))
    assert len(made["made"]) == 4 and made["failed"] == [] and made["net_attempts"] == 0
    assert made["shots"] == out["shots"]


# ── travel: a camera scan from one place in the frame to another ─────

def test_travel_focus_is_a_from_to_pair_of_place_words():
    a, b, words = depth.check_travel("left to right")
    assert a[:2] == (0.0, 0.5) and b[:2] == (1.0, 0.5) and words == "left to right"
    a, b, _ = depth.check_travel("Top-Left to bottom right")
    assert a[:2] == (0.0, 0.0) and b[:2] == (1.0, 1.0)
    assert depth.check_travel("left -> right")[1][:2] == (1.0, 0.5)
    assert depth.check_travel("0.2 to 0.8")[0][:2] == (0.2, 0.2)
    assert depth.check_travel("")[2] == "left to right"
    with pytest.raises(hands.StudioRefused, match="places in the frame, not things"):
        depth.check_travel("window to right")
    with pytest.raises(hands.StudioRefused, match="same place"):
        depth.check_travel("left to left")
    with pytest.raises(hands.StudioRefused, match="where it starts and where it ends"):
        depth.check_travel("right")


def test_travel_numbers_for_a_1600_by_903_key_frame_stay_inside_the_picture():
    a = 1920 / 1080
    t = depth.travel_plan(1600, 903, 1920, 1080, (0.0, 0.5), (1.0, 0.5), 1.0)
    assert t["crop"] == [0, 2, 1600, 900]
    tr = t["travel"]
    assert tr["zoom"] == pytest.approx(0.6, abs=1e-4)
    assert tr["center"] == [[-0.5911, 0.0], [0.5911, 0.0]]
    assert tr["offset"] == [[-0.7, -0.0], [0.7, 0.0]] and tr["height"] == depth.TRAVEL_HEIGHT
    X = 1600 / 900
    assert abs(tr["center"][1][0]) + a * tr["zoom"] + depth.TRAVEL_MARGIN <= X + 1e-3   # never past the edge
    assert t["upscale"] == 2.0 and t["shows"] == [960, 540]
    down = depth.travel_plan(1600, 903, 1920, 1080, (0.5, 0.0), (0.5, 1.0), 1.0)["travel"]
    assert down["center"] == [[0.0, 0.28], [0.0, -0.28]]                                  # top is +y in DepthFlow
    assert depth.travel_plan(1600, 903, 1080, 1080, (0, 0.5), (1, 0.5), 1)["upscale"] == 1.99
    strong = depth.travel_plan(1600, 903, 1920, 1080, (0.0, 0.5), (1.0, 0.5), 2.0)["travel"]
    assert strong["offset"][1][0] == 1.4


def test_travel_through_the_tool_warns_of_softness_refuses_vertical_and_hands_the_driver_its_path(house):
    out = depth.shot_from_still("claude", song="Night Market", beat=1, move="travel", focus="left to right",
                                _spawn=_spawn)
    assert out["upscaled"] == 2.0 and any("upscaled 2.00x" in w and "softer" in w for w in out["warnings"])
    assert any("slow to start and slow to stop" in n for n in out["notes"])
    assert Path(out["clip"]).name == "claude_beat01_travel.mp4" and "loops" not in out
    fake = FakeDriver()
    depth.run_plan(str(_plan_file(out["job_id"])), _driver=fake, _busy=lambda own: [])
    assert fake.calls[0]["spec"]["move"] == "travel" and fake.calls[0]["spec"]["travel"]["zoom"] == pytest.approx(0.6, abs=1e-4)
    with pytest.raises(hands.StudioRefused, match=r"upscaled 3\.54x.*mirrored copy"):
        depth.shot_from_still("claude", song="Night Market", beat=1, move="travel", shape="vertical", _spawn=_spawn)
    with pytest.raises(hands.StudioRefused, match="is for move='travel'"):
        depth.shot_from_still("claude", song="Night Market", beat=1, move="slide_right", focus="left to right",
                              _spawn=_spawn)


def test_the_driver_eases_travel_slow_to_start_and_slow_to_stop():
    import importlib.util
    spec = importlib.util.spec_from_file_location("depth_shot_driver", depth.DRIVER)
    driver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(driver)                     # only stdlib at import: nothing of DepthFlow loads
    assert driver.smoother(0) == 0 and driver.smoother(1) == 1 and driver.smoother(0.5) == pytest.approx(0.5)
    assert driver.smoother(0.1) < driver.smooth(0.1) and driver.smoother(0.9) > driver.smooth(0.9)
    assert "travel" in driver.MOVES and set(driver.MOVES) == set(depth.STILL_MOVES)


def test_moves_lists_are_read_or_refused():
    assert depth.parse_moves("", [1, 2, 6]) == {1: "push_in", 2: "slide_right", 6: "push_in"}
    assert depth.parse_moves("2 slide_left; 6=orbit", [1, 2, 6]) == {1: "push_in", 2: "slide_left", 6: "orbit"}
    with pytest.raises(hands.StudioRefused, match="no beat|beats 1 to 6"):
        depth.parse_moves("9 orbit", [1, 2, 6])
    with pytest.raises(hands.StudioRefused, match="move should be"):
        depth.parse_moves("1 wobble", [1, 2, 6])
