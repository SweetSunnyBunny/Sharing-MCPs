"""studio_tidy only ever lists and moves the maker's own leftovers inside STUDIO_HOME; removal is
a move into holding (emptied by time), and restore and file never overwrite anything."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from studio_test_base import TempHome

from studio import jobs, tidy
from studio.common import StudioRefused


class TidyTests(TempHome):
    def setUp(self):
        super().setUp()
        s = self.settings
        self.mine = s.work_dir("Robin")
        (self.mine / "test_cut.mp4").write_bytes(b"x" * 2048)
        (self.mine / "palettes").mkdir()
        (self.mine / "palettes" / "p.png").write_bytes(b"p")
        theirs = s.work_dir("Sky")
        (theirs / "their_cut.mp4").write_bytes(b"y" * 100)
        # projects: one only mine, one shared, one made for someone, one with no job at all
        self.p_mine = self._project("hf-figure-star-happy-bounce", ["Robin"])
        self.p_shared = self._project("hf-lyric-paper-boats", ["Robin", "Sky"])
        self.p_gift = self._project("hf-mv-lighthouse", ["Robin"], made_for="a friend")
        self._project("hf-orphan", [])
        # the things tidy must never touch
        self.cache = s.timing_dir / "paper_boats-1234abcd"
        self.cache.mkdir(parents=True)
        (self.cache / "song.lines.json").write_text("[]", encoding="utf-8")
        song = s.song_folders_dirs[0] / "Paper_Boats"
        song.mkdir(parents=True)
        (song / "beat_map.md").write_text("0:00 - 0:05 fog\n", encoding="utf-8")
        s.finished_dir.mkdir(parents=True, exist_ok=True)
        (s.finished_dir / "already_there.mp4").write_bytes(b"z")
        # an old finished job of mine
        old = jobs.start("render", "Robin", "old one", {}, _spawn=lambda j, l: 0)
        job = jobs.read(old["job_id"])
        job.update(status="done", finished_at=(datetime.now() - timedelta(days=20)).astimezone().isoformat())
        jobs.write(job)
        self.old_job = jobs.job_folder(old["job_id"])

    def _project(self, name: str, makers: list[str], made_for: str = "") -> Path:
        proj = self.settings.projects_dir / name
        (proj / "out" / "drafts").mkdir(parents=True)
        (proj / "out" / "drafts" / "draft.mp4").write_bytes(b"d" * 512)
        (proj / "out" / "final.mp4").write_bytes(b"f" * 1024)
        (proj / "index.html").write_text("<html></html>", encoding="utf-8")
        for who in makers:
            j = jobs.start("render", who, name, {"project": str(proj), "made_for": made_for}, _spawn=lambda a, b: 0)
            rec = jobs.read(j["job_id"])
            rec.update(status="done", finished_at=datetime.now().astimezone().isoformat())
            jobs.write(rec)
        return proj

    def _paths(self, listing: dict, group: str) -> dict:
        return {Path(i["path"]).resolve(): i for i in listing["groups"].get(group, {}).get("items", [])}

    def test_the_list_shows_only_what_is_provably_mine(self):
        out = tidy.studio_tidy("Robin", "list")
        work = self._paths(out, "work")
        self.assertIn((self.mine / "test_cut.mp4").resolve(), work)
        everything = json.dumps(out)
        self.assertNotIn("their_cut", everything)
        self.assertNotIn("hf-lyric-paper-boats", everything)       # shared with another maker
        self.assertNotIn("hf-orphan", json.dumps(out["groups"].get("projects", {})))
        self.assertNotIn(str(self.cache), everything)
        self.assertNotIn("Paper_Boats", everything)
        self.assertNotIn("already_there", everything)
        projects = self._paths(out, "projects")
        self.assertEqual(projects[self.p_mine.resolve()]["can"], "remove")
        self.assertEqual(projects[self.p_gift.resolve()]["can"], "look")
        self.assertIn((self.p_mine / "out" / "drafts" / "draft.mp4").resolve(), self._paths(out, "drafts"))
        self.assertIn(self.old_job.resolve(), self._paths(out, "jobs"))

    def test_remove_moves_into_holding_logs_it_and_restore_puts_it_back(self):
        target = self.mine / "test_cut.mp4"
        out = tidy.studio_tidy("Robin", "remove", [str(target)])
        self.assertTrue(out["ok"], out)
        self.assertFalse(target.exists())
        held = Path(out["removed"][0]["held_at"])
        self.assertTrue(held.is_file())
        self.assertTrue(str(held).startswith(str(self.settings.holding_dir)))
        log = (self.settings.holding_dir / "holding_log.jsonl").read_text(encoding="utf-8")
        self.assertIn('"action": "remove"', log)
        listed = tidy.studio_tidy("Robin", "list")
        self.assertEqual(listed["holding"]["count"], 1)
        back = tidy.studio_tidy("Robin", "restore", [str(target)])
        self.assertTrue(back["ok"], back)
        self.assertTrue(target.is_file())
        self.assertEqual(tidy.studio_tidy("Robin", "list")["holding"]["count"], 0)

    def test_remove_refuses_what_is_not_mine_or_made_for_someone(self):
        s = self.settings
        for path in (s.work_root / "sky" / "their_cut.mp4", self.cache, self.p_shared, self.p_gift,
                     s.finished_dir / "already_there.mp4", s.song_folders_dirs[0] / "Paper_Boats"):
            out = tidy.studio_tidy("Robin", "remove", [str(path)])
            self.assertFalse(out["ok"], path)
            self.assertTrue(Path(path).exists(), path)
        self.assertIn("made for someone", tidy.studio_tidy("Robin", "remove", [str(self.p_gift)])["refused"][0]["why"])
        with self.assertRaises(StudioRefused):
            tidy.studio_tidy("Robin", "remove")

    def test_holding_is_emptied_by_time(self):
        target = self.mine / "test_cut.mp4"
        held = Path(tidy.studio_tidy("Robin", "remove", [str(target)])["removed"][0]["held_at"])
        log = self.settings.holding_dir / "holding_log.jsonl"
        lines = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
        lines[0]["when"] = (datetime.now() - timedelta(days=31)).isoformat(timespec="seconds")
        log.write_text("".join(json.dumps(l) + "\n" for l in lines), encoding="utf-8")
        out = tidy.studio_tidy("Robin", "list")
        self.assertEqual(out.get("emptied_from_holding"), 1)
        self.assertFalse(held.exists())
        self.assertIn('"action": "purge"', log.read_text(encoding="utf-8"))

    def test_file_copies_a_finished_video_never_over_a_file(self):
        final = self.p_mine / "out" / "final.mp4"
        first = tidy.studio_tidy("Robin", "file", [str(final)])
        second = tidy.studio_tidy("Robin", "file", [str(final)])
        a, b = Path(first["filed"][0]["filed_as"]), Path(second["filed"][0]["filed_as"])
        self.assertNotEqual(a, b)
        self.assertTrue(a.is_file() and b.is_file() and final.is_file())
        self.assertEqual((self.settings.finished_dir / "already_there.mp4").read_bytes(), b"z")
        gift_final = self.p_gift / "out" / "final.mp4"
        self.assertTrue(tidy.studio_tidy("Robin", "file", [str(gift_final)])["ok"])       # filed, never removed
        refused = tidy.studio_tidy("Robin", "file", [str(self.p_shared / "out" / "final.mp4")])
        self.assertFalse(refused["ok"])
        with self.assertRaises(StudioRefused):
            tidy.studio_tidy("Robin", "file", [str(final)], to="somewhere")
