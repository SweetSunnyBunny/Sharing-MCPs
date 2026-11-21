"""The optional DepthFlow add-on, with DepthFlow FAKED: no real render, no model, no network."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from studio_test_base import TempHome

from studio import config, depth, jobs
from studio.common import StudioRefused


def _picture(path: Path, size=(640, 360)) -> Path:
    from PIL import Image, ImageDraw
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, (40, 70, 110))
    d = ImageDraw.Draw(im)
    d.ellipse((size[0] * 0.3, size[1] * 0.3, size[0] * 0.6, size[1] * 0.8), fill=(230, 180, 90))
    im.save(path)
    return path


class DepthBase(TempHome):
    def setUp(self):
        super().setUp()
        self.tools = self.home / "fake-depthflow"
        (self.tools / "venv").mkdir(parents=True)
        self.py = self.tools / "venv" / "python.exe"
        self.py.write_text("not really python", encoding="utf-8")
        self.weights = self.tools / "weights" / "Depth-Anything-V2-Small-hf"
        self.weights.mkdir(parents=True)
        (self.weights / "model.safetensors").write_bytes(b"0")
        (self.weights / "config.json").write_text(json.dumps({"backbone_config": {"hidden_size": 384}}),
                                                  encoding="utf-8")
        self.write_config(depthflow_python=str(self.py), depthflow_weights=str(self.weights))
        self.pic = _picture(self.home / "pictures" / "harbour.png")
        self.spawned = []

    def spawn(self, job_id, log):
        self.spawned.append(job_id)
        return 0


class TheBox(DepthBase):
    def test_the_environment_holds_no_secret_and_is_offline(self):
        planted = {"OPENAI_API_KEY": "x1", "HF_TOKEN": "x2", "GITHUB_TOKEN": "x3", "AWS_SECRET_ACCESS_KEY": "x4",
                   "MY_PASSWORD": "x5", "SESSION_COOKIE": "x6", "ANTHROPIC_API_KEY": "x7", "SOME_AUTH": "x8",
                   "DB_CREDENTIALS": "x9", "PRIVATE_KEY": "x10", "PYTHONPATH": "/somewhere"}
        with mock.patch.dict(os.environ, planted):
            env = depth.depth_env()
        for name, value in planted.items():
            self.assertNotIn(name, env)
            self.assertNotIn(value, env.values())
        self.assertEqual(env["HF_HUB_OFFLINE"], "1")
        self.assertEqual(env["TRANSFORMERS_OFFLINE"], "1")
        self.assertEqual(env["HF_HUB_DISABLE_TELEMETRY"], "1")
        self.assertEqual(env["DEPTHFLOW_NETGUARD"], "1")
        self.assertEqual(env["WINDOW_BACKEND"], "headless")
        self.assertTrue(env["HF_HOME"].startswith(str(self.home)))
        self.assertTrue(env["TEMP"].startswith(str(self.home)))

    def test_the_driver_runs_isolated_and_never_a_depthflow_or_shaderflow_command(self):
        cmd = depth.driver_command(Path("spec.json"))
        self.assertEqual(cmd[:4], [str(self.py), "-X", "utf8", "-I"])
        self.assertEqual(Path(cmd[4]).name, "depth_shot.py")
        text = depth.DRIVER.read_text(encoding="utf-8")
        self.assertIn("socket.socket.connect = _guard", text)
        self.assertIn("os._exit(0)", text)
        self.assertIn("local_files_only=True", text)
        self.assertIn('"://" in src', text)
        self.assertNotIn("subprocess", text)

    def test_the_box_refuses_a_dotenv_above_or_python_files_inside(self):
        depth.check_box()
        (self.home / ".env").write_text("X=1", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            depth.check_box()
        (self.home / ".env").unlink()
        (depth.box_dir() / "planted.py").write_text("print(1)", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            depth.check_box()

    def test_missing_pieces_are_refused_plainly_and_nothing_is_fetched(self):
        self.write_config()
        with self.assertRaisesRegex(StudioRefused, "optional add-on"):
            depth.need_depthflow()
        self.write_config(depthflow_python=str(self.tools / "nope.exe"), depthflow_weights=str(self.weights))
        with self.assertRaisesRegex(StudioRefused, "isn't there"):
            depth.need_depthflow()
        empty = self.tools / "weights" / "empty"
        empty.mkdir()
        self.write_config(depthflow_python=str(self.py), depthflow_weights=str(empty))
        with self.assertRaisesRegex(StudioRefused, "Nothing was downloaded"):
            depth.need_depthflow()

    def test_only_small_weights_are_allowed(self):
        big = self.tools / "weights" / "Depth-Anything-V2-Large-hf"
        big.mkdir()
        (big / "model.safetensors").write_bytes(b"0")
        (big / "config.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(StudioRefused, "CC BY-NC 4.0"):
            depth.check_weights(big)
        odd = self.tools / "weights" / "renamed"
        odd.mkdir()
        (odd / "model.safetensors").write_bytes(b"0")
        (odd / "config.json").write_text(json.dumps({"backbone_config": {"hidden_size": 1024}}), encoding="utf-8")
        with self.assertRaisesRegex(StudioRefused, "not Depth Anything V2 Small"):
            depth.check_weights(odd)
        depth.check_weights(self.weights)


class TheWords(unittest.TestCase):
    def test_every_move_and_its_forgiving_forms(self):
        for move in depth.STILL_MOVES:
            self.assertEqual(depth.check_move(move), move)
            self.assertEqual(depth.check_move(move.replace("_", " ").title()), move)
            self.assertEqual(depth.check_move(move.replace("_", "-").upper()), move)
            self.assertEqual(depth.check_move(move.replace("_", "")), move)
        with self.assertRaisesRegex(StudioRefused, "push_in"):
            depth.check_move("zoomies")

    def test_strength_and_seconds_say_why(self):
        self.assertEqual(depth.check_strength(""), 1.0)
        self.assertEqual(depth.check_strength(2), 2.0)
        with self.assertRaisesRegex(StudioRefused, "smears"):
            depth.check_strength(2.5)
        with self.assertRaisesRegex(StudioRefused, "barely show"):
            depth.check_strength(0.2)
        with self.assertRaisesRegex(StudioRefused, "number"):
            depth.check_strength("lots")
        self.assertEqual(depth._seconds_given(0), 0.0)
        with self.assertRaisesRegex(StudioRefused, "stops reading as a shot"):
            depth._seconds_given(31)
        with self.assertRaises(StudioRefused):
            depth._seconds_given(-1)

    def test_focus_words_numbers_and_pairs(self):
        self.assertEqual(depth.check_focus("")[:2], (0.5, 0.5))
        self.assertEqual(depth.check_focus("Top Left")[:2], (0.0, 0.0))
        self.assertEqual(depth.check_focus("right")[:2], (1.0, 0.5))
        self.assertEqual(depth.check_focus("0.57")[:2], (0.57, 0.57))
        self.assertEqual(depth.check_focus("25%")[:2], (0.25, 0.25))
        for bad in ("left right", "1.5", "the window"):
            with self.assertRaises(StudioRefused):
                depth.check_focus(bad)
        a, b, words = depth.check_travel("")
        self.assertEqual((a[:2], b[:2], words), ((0.0, 0.5), (1.0, 0.5), "left to right"))
        a, b, _ = depth.check_travel("top left -> bottom right")
        self.assertEqual((a[:2], b[:2]), ((0.0, 0.0), (1.0, 1.0)))
        with self.assertRaisesRegex(StudioRefused, "places in the frame"):
            depth.check_travel("the boat to right")
        with self.assertRaisesRegex(StudioRefused, "same place"):
            depth.check_travel("left to left")

    def test_crops_keep_the_output_shape(self):
        self.assertEqual(depth.crop_box(1600, 900, 1080, 1920, 0.5, 0.5), (547, 0, 506, 900))
        self.assertEqual(depth.crop_box(1600, 900, 1080, 1920, 0.0, 0.5)[0], 0)
        self.assertEqual(depth.crop_box(1600, 900, 1920, 1080, 0.5, 0.5), (0, 0, 1600, 900))

    def test_travel_stays_inside_the_picture_and_says_its_upscale(self):
        plan = depth.travel_plan(1600, 900, 1920, 1080, (0.0, 0.5), (1.0, 0.5), 1.0)
        tr = plan["travel"]
        aspect = 1600 / 900
        for cx, _cy in tr["center"]:
            self.assertLessEqual(abs(cx) + (1920 / 1080) * tr["zoom"], aspect - depth.TRAVEL_MARGIN + 1e-6)
        self.assertGreater(plan["upscale"], 1.0)
        self.assertAlmostEqual(tr["offset"][0][0], -tr["offset"][1][0])

    def test_the_driver_eases_travel_slow_to_start_and_slow_to_stop(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("depth_shot_for_test", depth.DRIVER)
        mod = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, {"DEPTHFLOW_NETGUARD": "0"}):
            spec.loader.exec_module(mod)
        self.assertEqual(mod.smoother(0), 0)
        self.assertEqual(mod.smoother(1), 1)
        self.assertLess(mod.smoother(0.1), 0.1 * 0.2)
        self.assertGreater(mod.smoother(0.9), 1 - 0.1 * 0.2)

    def test_moves_for_every_beat(self):
        chosen = depth.parse_moves("", [1, 2, 3, 6])
        self.assertEqual(chosen, {1: "push_in", 2: "slide_right", 3: "pull_back", 6: "push_in"})
        self.assertEqual(set(depth.parse_moves("orbit", [1, 2]).values()), {"orbit"})
        chosen = depth.parse_moves("1 push_in, beat 2: travel", [1, 2, 3])
        self.assertEqual(chosen, {1: "push_in", 2: "travel", 3: "pull_back"})
        with self.assertRaisesRegex(StudioRefused, "beat 9"):
            depth.parse_moves("9 orbit", [1, 2])


class OneShot(DepthBase):
    def test_a_picture_and_seconds_queue_one_heavy_job_and_reserve_its_name(self):
        r = depth.shot_from_still("Wren", picture=str(self.pic), seconds=5, move="Push In", _spawn=self.spawn)
        self.assertEqual(r["status"], "queued")
        job = jobs.read(r["job_id"])
        self.assertEqual(job["kind"], "still_shot")
        self.assertTrue(job["heavy"])
        self.assertEqual(job["made_by"], "Wren")
        self.assertEqual(len(job["items"]), 1)
        clip = Path(r["clip"])
        self.assertTrue(str(clip).startswith(str(self.settings.work_root)))
        record = json.loads(Path(r["record"]).read_text(encoding="utf-8"))
        self.assertEqual(record["status"], "queued")
        self.assertEqual(record["job_id"], r["job_id"])
        self.assertIn("Apache-2.0", record["made_with"])
        r2 = depth.shot_from_still("Wren", picture=str(self.pic), seconds=5, move="push_in", _spawn=self.spawn)
        self.assertNotEqual(r["clip"], r2["clip"])
        self.assertTrue(Path(r2["clip"]).stem.endswith("_2"))

    def test_a_picture_alone_needs_seconds_and_small_pictures_are_refused(self):
        with self.assertRaisesRegex(StudioRefused, "seconds="):
            depth.shot_from_still(picture=str(self.pic), _spawn=self.spawn)
        tiny = _picture(self.home / "pictures" / "tiny.png", (200, 120))
        with self.assertRaisesRegex(StudioRefused, "256"):
            depth.shot_from_still(picture=str(tiny), seconds=3, _spawn=self.spawn)
        with self.assertRaisesRegex(StudioRefused, "travel"):
            depth.shot_from_still(picture=str(self.pic), seconds=3, focus="left to right", _spawn=self.spawn)
        with self.assertRaisesRegex(StudioRefused, "song="):
            depth.shot_from_still(picture="", beat=2, _spawn=self.spawn)
        self.assertEqual(self.spawned, [])

    def test_upscaling_is_warned_and_vertical_travel_refused(self):
        r = depth.shot_from_still(picture=str(self.pic), seconds=3, _spawn=self.spawn)
        self.assertTrue(any("upscaled" in w for w in r["warnings"]))
        with self.assertRaisesRegex(StudioRefused, "too soft"):
            depth.shot_from_still(picture=str(self.pic), seconds=3, move="travel", shape="vertical",
                                  _spawn=self.spawn)

    def test_a_beat_takes_its_one_key_frame_and_its_length(self):
        folder = self.home / "song-folders" / "Paper_Boats"
        frames = folder / "key_frames"
        _picture(frames / "01_0-00_harbour_at_dawn.png")
        _picture(frames / "02_0-12_boats_on_the_tide.png")
        _picture(frames / "03_0-12_gulls.png")
        read = {"song": "Paper Boats", "folder": str(folder), "beats": [
            {"n": 1, "start": "0:00", "end": "0:12", "words": "the harbour wakes", "key_frames": ["01_0-00_harbour_at_dawn.png"]},
            {"n": 2, "start": "0:12", "end": "0:20", "words": "boats and gulls",
             "key_frames": ["02_0-12_boats_on_the_tide.png", "03_0-12_gulls.png"]},
            {"n": 3, "start": "0:20", "end": "0:58", "words": "a long calm", "key_frames": ["01_0-00_harbour_at_dawn.png"]},
            {"n": 4, "start": "0:58", "end": "1:04", "words": "nothing drawn yet", "key_frames": []},
        ]}
        with mock.patch.object(depth, "_read_beats", return_value=read):
            r = depth.shot_from_still(song="Paper Boats", beat=1, _spawn=self.spawn)
            self.assertEqual(r["shot"]["start"], 0.0)
            self.assertEqual(r["shot"]["end"], 12.0)
            self.assertEqual(r["beat_words"], "the harbour wakes")
            with self.assertRaisesRegex(StudioRefused, "2 key frames"):
                depth.shot_from_still(song="Paper Boats", beat=2, _spawn=self.spawn)
            r2 = depth.shot_from_still(song="Paper Boats", beat=2, picture="03_0-12_gulls.png", _spawn=self.spawn)
            self.assertIn("gulls", r2["picture"])
            with self.assertRaisesRegex(StudioRefused, "no key frame"):
                depth.shot_from_still(song="Paper Boats", beat=4, _spawn=self.spawn)
            with self.assertRaisesRegex(StudioRefused, "38 s long"):
                depth.shot_from_still(song="Paper Boats", beat=3, _spawn=self.spawn)
            many = depth.shots_from_beats(song="Paper Boats", _spawn=self.spawn)
        self.assertEqual(many["count"], 1)
        self.assertEqual({s["beat"] for s in many["skipped"]}, {2, 3, 4})
        before = sorted(p.name for p in folder.rglob("*"))
        self.assertEqual(before, sorted(p.name for p in folder.rglob("*")))


class TheRunner(DepthBase):
    def _fake_driver(self, made):
        def driver(cmd, env, cwd, timeout):
            spec = json.loads(Path(cmd[-1]).read_text(encoding="utf-8"))
            made.append({"spec": spec, "env": env, "cwd": cwd, "timeout": timeout, "cmd": cmd})
            Path(spec["out"]).write_bytes(b"fake mp4")
            if not Path(spec["depth_png"]).exists():
                Path(spec["depth_png"]).write_bytes(b"fake depth")
            return 0, 'RESULT {"net_attempts": 0, "netguard": true}\n'
        return driver

    def test_the_runner_uses_the_box_and_the_clean_env_and_reuses_the_depth(self):
        r1 = depth.shot_from_still(picture=str(self.pic), seconds=4, _spawn=self.spawn)
        r2 = depth.shot_from_still(picture=str(self.pic), seconds=4, move="orbit", _spawn=self.spawn)
        made = []
        out1 = depth.run_still_shot_job(jobs.read(r1["job_id"]), _driver=self._fake_driver(made))
        out2 = depth.run_still_shot_job(jobs.read(r2["job_id"]), _driver=self._fake_driver(made))
        self.assertNotIn("error", out1)
        self.assertTrue(Path(r1["clip"]).is_file())
        self.assertFalse(Path(json.loads(Path(r1["record"]).read_text())["rendering"]).exists())
        self.assertEqual(made[0]["cwd"], str(depth.box_dir()))
        self.assertEqual(made[0]["timeout"], 180 + 40)
        self.assertEqual(made[0]["env"]["HF_HUB_OFFLINE"], "1")
        self.assertEqual(made[0]["spec"]["depth_from"], "")
        self.assertEqual(made[1]["spec"]["depth_from"], r1["depth_map"])
        self.assertEqual(out2["net_attempts"], 0)
        self.assertEqual(json.loads(Path(r1["record"]).read_text())["status"], "done")

    def test_a_failure_leaves_nothing_half_made_and_an_existing_clip_is_never_overwritten(self):
        r = depth.shot_from_still(picture=str(self.pic), seconds=4, _spawn=self.spawn)

        def broken(cmd, env, cwd, timeout):
            spec = json.loads(Path(cmd[-1]).read_text(encoding="utf-8"))
            Path(spec["out"]).write_bytes(b"half")
            return 1, 'RESULT {"error": true}\n'

        out = depth.run_still_shot_job(jobs.read(r["job_id"]), _driver=broken)
        self.assertIn("error", out)
        self.assertFalse(Path(r["clip"]).exists())
        record = json.loads(Path(r["record"]).read_text(encoding="utf-8"))
        self.assertEqual(record["status"], "failed")
        self.assertFalse(Path(record["rendering"]).exists())
        Path(r["clip"]).write_bytes(b"someone else's")
        out = depth.run_still_shot_job(jobs.read(r["job_id"]), _driver=self._fake_driver([]))
        self.assertIn("never overwritten", out["error"])
        self.assertEqual(Path(r["clip"]).read_bytes(), b"someone else's")

    def test_the_job_runs_under_the_heavy_lock(self):
        r = depth.shot_from_still(picture=str(self.pic), seconds=4, _spawn=self.spawn)
        seen = []

        def driver(cmd, env, cwd, timeout):
            seen.append((config.load().jobs_dir / jobs.HEAVY_LOCK_NAME).exists())
            return self._fake_driver([])(cmd, env, cwd, timeout)

        done = jobs.run(r["job_id"], _fn=lambda job: depth.run_still_shot_job(job, _driver=driver))
        self.assertEqual(done["status"], "done")
        self.assertEqual(seen, [True])
        self.assertFalse((config.load().jobs_dir / jobs.HEAVY_LOCK_NAME).exists())


@unittest.skipUnless(os.environ.get("STUDIO_REAL_TOOLS") == "1" and os.environ.get("STUDIO_REAL_DEPTHFLOW_PYTHON")
                     and os.environ.get("STUDIO_REAL_DEPTHFLOW_WEIGHTS"),
                     "opt-in: STUDIO_REAL_TOOLS=1 plus STUDIO_REAL_DEPTHFLOW_PYTHON and STUDIO_REAL_DEPTHFLOW_WEIGHTS")
class RealDepthFlow(TempHome):
    """One real 3-second clip from a picture drawn here. Slow (a model load) and needs the add-on."""

    def test_one_real_clip_offline(self):
        from PIL import Image, ImageDraw
        self.write_config(depthflow_python=os.environ["STUDIO_REAL_DEPTHFLOW_PYTHON"],
                          depthflow_weights=os.environ["STUDIO_REAL_DEPTHFLOW_WEIGHTS"])
        pic = self.home / "pictures" / "hills.png"
        pic.parent.mkdir(parents=True)
        im = Image.new("RGB", (960, 540), (150, 190, 230))
        d = ImageDraw.Draw(im)
        d.ellipse((620, 60, 760, 200), fill=(250, 230, 160))
        d.polygon([(0, 380), (300, 250), (620, 390), (960, 300), (960, 540), (0, 540)], fill=(80, 120, 90))
        d.polygon([(0, 470), (420, 400), (960, 480), (960, 540), (0, 540)], fill=(50, 85, 60))
        d.rectangle((140, 330, 190, 470), fill=(90, 60, 40))
        d.ellipse((95, 250, 235, 370), fill=(40, 110, 60))
        im.save(pic)
        r = depth.shot_from_still(picture=str(pic), seconds=3, move="push_in", _spawn=lambda *a: 0)
        done = jobs.run(r["job_id"])
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertTrue(Path(r["clip"]).stat().st_size > 10_000)
        self.assertEqual(done["net_attempts"], 0)


if __name__ == "__main__":
    unittest.main()
