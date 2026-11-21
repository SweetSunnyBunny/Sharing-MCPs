"""The film door: Remotion and HyperFrames renders run as tracked background jobs."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from services import film_door as door
from services import studio_ledger as ledger


@pytest.fixture
def studio(tmp_path):
    s = tmp_path / "remotion-studio"
    (s / "out").mkdir(parents=True)
    (s / "package.json").write_text("{}", encoding="utf-8")
    with patch.object(door, "STUDIO", s), patch.object(door, "JOBS", tmp_path / "jobs"), \
            patch.object(ledger, "LEDGER", tmp_path / "studio" / "ledger.jsonl"):
        yield tmp_path


def _rows(tmp_path):
    p = tmp_path / "studio" / "ledger.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def _fake_render(job):
    Path(job["out"]).write_bytes(b"a film")
    return 0


def _start(**kw):
    spawned = []
    job = door.start("avery", "OrbitDemo", "Orbit Demo", _spawn=lambda jid, log: spawned.append(jid) or 4242, **kw)
    return job, spawned


def test_only_a_known_identity_can_start_a_film(studio):
    with pytest.raises(door.FilmRefused):
        door.start("", "OrbitDemo", "Orbit Demo", _spawn=lambda *a: 1)
    with pytest.raises(door.FilmRefused):
        door.start("mallory", "OrbitDemo", "Orbit Demo", _spawn=lambda *a: 1)
    assert not (studio / "jobs").exists()


def test_a_bad_composition_id_is_refused(studio):
    for comp in ("../evil", "Orbit Demo", "1abc", "a;rm"):
        with pytest.raises(door.FilmRefused):
            door.plan("avery", comp, "x")


def test_start_queues_and_hands_off_without_rendering(studio):
    job, spawned = _start(made_for="Owner")
    assert job["status"] == "queued" and job["made_by"] == "Avery"
    assert spawned == [job["job_id"]] and job["runner_pid"] == 4242
    assert job["out"].endswith("orbit_demo.mp4")
    assert door.status(job["job_id"])["status"] == "queued"
    assert _rows(studio) == []


def test_start_never_rolls_back_a_runner_that_got_there_first(studio):
    # A Windows race: the detached runner can read and rewrite job.json
    # before start() has finished, and start() must not then write it again.
    def eager_runner(jid, log):
        door.run(jid, _render_fn=_fake_render, _arm=lambda job: {"timer_id": 1})
        return 4242
    job = door.start("avery", "OrbitDemo", "Orbit Demo", _spawn=eager_runner)
    assert job["runner_pid"] == 4242
    assert door.status(job["job_id"])["status"] == "done"
    assert (studio / "jobs" / job["job_id"] / "runner.pid").read_text() == "4242"
    assert not list((studio / "jobs" / job["job_id"]).glob("*.tmp"))


def test_the_door_never_overwrites_a_film(studio):
    (studio / "remotion-studio" / "out" / "orbit_demo.mp4").write_bytes(b"the one already given")
    with pytest.raises(door.FilmRefused, match="never overwrites"):
        door.plan("avery", "OrbitDemo", "Orbit Demo")
    j = door.plan("avery", "OrbitDemo", "Orbit Demo", version="v2")
    assert j["out"].endswith("orbit_demo_v2.mp4")
    with pytest.raises(door.FilmRefused):
        door.plan("avery", "OrbitDemo", "Orbit Demo", version="final")


def test_props_must_live_inside_the_studio(studio):
    outside = studio / "props.json"
    outside.write_text("{}", encoding="utf-8")
    with pytest.raises(door.FilmRefused):
        door.plan("avery", "OrbitDemo", "Orbit Demo", props_path=str(outside))
    inside = studio / "remotion-studio" / "p.json"
    inside.write_text("{}", encoding="utf-8")
    assert door.plan("avery", "OrbitDemo", "Orbit Demo", props_path="p.json")["props"] == str(inside)


def test_a_finished_render_writes_its_receipt_and_wakes_the_maker(studio):
    job, _ = _start(made_for="Owner", draft=False)
    armed = []
    done = door.run(job["job_id"], _render_fn=_fake_render, _arm=lambda j: armed.append(j) or {"timer_id": 7})
    assert done["status"] == "done" and done["receipt_written"] is True
    [row] = _rows(studio)
    assert row["road"] == "remotion" and row["made_by"] == "Avery"
    assert row["provenance"] == "given-to" and row["to"] == "owner"
    assert row["title"] == "Orbit Demo" and row["draft_known"] is False
    assert done["wake"] == {"timer_id": 7}
    assert "finished rendering" in door._wake_context(armed[0])
    assert door.status(job["job_id"])["status"] == "done"


def test_a_failed_render_writes_no_receipt_but_still_wakes(studio):
    job, _ = _start()
    armed = []
    failed = door.run(job["job_id"], _render_fn=lambda j: 1, _arm=lambda j: armed.append(j) or {"timer_id": 8})
    assert failed["status"] == "failed" and "exited 1" in failed["error"]
    assert _rows(studio) == []
    assert "did NOT render" in door._wake_context(armed[0])


def test_a_render_that_crashes_still_lands_a_status(studio):
    job, _ = _start()

    def boom(j):
        raise OSError("npx not found")

    out = door.run(job["job_id"], _render_fn=boom, _arm=lambda j: {"timer_id": 9})
    assert out["status"] == "failed" and "npx not found" in out["error"]


def test_a_wake_that_cannot_arm_is_recorded_not_raised(studio):
    job, _ = _start()

    def no_server(j):
        raise ConnectionError("server is down")

    out = door.run(job["job_id"], _render_fn=_fake_render, _arm=no_server)
    assert out["status"] == "done" and "server is down" in out["wake"]["error"]


def test_a_job_only_runs_once(studio):
    job, _ = _start()
    door.run(job["job_id"], _render_fn=_fake_render, _arm=lambda j: {})
    again = door.run(job["job_id"], _render_fn=lambda j: pytest.fail("rendered twice"), _arm=lambda j: {})
    assert again["status"] == "done"


def test_jobs_for_reads_only_my_own(studio):
    mine, _ = _start()
    door.start("rowan", "Sketch", "Sketch test", _spawn=lambda *a: 1)
    assert [j["job_id"] for j in door.jobs_for("Avery")] == [mine["job_id"]]


def test_status_refuses_a_path_for_an_id(studio):
    with pytest.raises(door.FilmRefused):
        door.status("../../etc")


def test_a_receipt_that_cannot_write_still_lands_a_status_and_wakes(studio):
    """Anything append_made throws must not strand the job at rendering."""
    job, _ = _start()
    armed = []

    def locked(*a, **kw):
        raise OSError("the mp4 is held by another process")

    with patch.object(ledger, "append_made", locked):
        out = door.run(job["job_id"], _render_fn=_fake_render, _arm=lambda j: armed.append(j) or {"timer_id": 10})
    assert out["status"] == "done" and out["receipt_written"] is False
    assert "OSError" in out["receipt_error"] and "held by another process" in out["receipt_error"]
    assert out["wake"] == {"timer_id": 10}
    assert "did NOT write" in door._wake_context(armed[0])
    assert door.status(job["job_id"])["status"] == "done"


def test_props_go_into_the_receipt_in_the_ledger_name_form(studio):
    props = studio / "remotion-studio" / "props" / "scene.json"
    props.parent.mkdir(parents=True)
    props.write_text("{}", encoding="utf-8")
    seen = {}

    def spy(path, **kw):
        seen.update(kw)
        return {"written": True}

    job, _ = _start(props_path=str(props))
    with patch.object(ledger, "append_made", spy):
        door.run(job["job_id"], _render_fn=_fake_render, _arm=lambda j: {"timer_id": 11})
    assert seen["made_from"] == [ledger._ledger_name(props)]


# --- drafts, render settings, still probes ---------------

def test_a_draft_renders_where_media_tidy_cannot_ship_it(studio):
    from services import media_tidy
    j = door.plan("avery", "RiverBend", "River Bend", draft=True)
    assert Path(j["out"]).parent == studio / "remotion-studio" / "out" / "drafts"
    final = door.plan("avery", "RiverBend", "River Bend", draft=False)
    assert Path(final["out"]).parent == studio / "remotion-studio" / "out"
    # the real sweep: a draft in out/drafts is not a candidate, a final in out/ is
    for p in (j["out"], final["out"]):
        Path(p).parent.mkdir(parents=True, exist_ok=True)
        Path(p).write_bytes(b"x")
    shipped = {p.name for p, _ in media_tidy.pack_video_candidates(sources=(), films_dir=studio)}
    assert shipped == {"river_bend.mp4"} and Path(j["out"]).is_file()


def test_render_settings_reach_the_command_and_bad_ones_are_refused(studio):
    j = door.plan("avery", "RiverBend", "River Bend", scale=0.5, crf=18, concurrency=6)
    cmd = door._render_cmd(j)
    assert "--scale=0.5" in cmd and "--crf=18" in cmd and "--concurrency=6" in cmd
    plain = door._render_cmd(door.plan("avery", "RiverBend", "River Bend"))
    assert not any(a.startswith(("--scale", "--crf", "--concurrency")) for a in plain)
    for bad in ({"scale": 0}, {"scale": 2}, {"crf": 60}, {"crf": 18.5}, {"concurrency": 0},
                {"concurrency": "6; del"}, {"scale": True}):
        with pytest.raises(door.FilmRefused):
            door.plan("avery", "RiverBend", "River Bend", **bad)


def test_a_probe_asks_for_a_few_real_frames(studio):
    j = door.probe_plan("avery", "TitleCard", [80, 0, 40, 40])
    assert j["kind"] == "stills" and j["frames"] == [0, 40, 80]
    assert Path(j["out_dir"]).parent.name == j["job_id"]
    assert door.probe_plan("avery", "TitleCard", 12)["frames"] == [12]
    for bad in ([], [-1], list(range(9)), ["one"], "../x"):
        with pytest.raises(door.FilmRefused):
            door.probe_plan("avery", "TitleCard", bad)
    with pytest.raises(door.FilmRefused):
        door.probe_plan("mallory", "TitleCard", [0])


def _fake_calls(fail_frames=()):
    calls = []

    def call(cmd, log, deadline):
        calls.append(cmd)
        if cmd[2] == "bundle":
            Path(cmd[3].split("=", 1)[1]).mkdir(parents=True)
            return 0
        frame = int(cmd[-1].split("=")[1])
        if frame in fail_frames:
            return 1
        Path(cmd[5]).write_bytes(b"png")
        return 0
    return calls, call


def test_a_probe_bundles_once_writes_no_receipt_arms_no_wake_and_drops_the_bundle(studio):
    job = door.probe("avery", "TitleCard", [0, 40, 89], _spawn=lambda *a: 1)
    calls, call = _fake_calls(fail_frames={89})
    done = door.run(job["job_id"], _render_fn=lambda j: door._probe_stills(j, _call=call),
                    _arm=lambda j: pytest.fail("a probe must not wake anyone"))
    assert [c[2] for c in calls] == ["bundle", "still", "still", "still"]
    assert all(c[3] == str(studio / "jobs" / job["job_id"] / "bundle") for c in calls[1:])
    assert done["status"] == "done" and [Path(p).name for p in done["stills"]] == [
        "frame_00000.png", "frame_00040.png"]
    assert done["missed"] == {"89": "remotion exited 1"}
    assert not (studio / "jobs" / job["job_id"] / "bundle").exists()
    assert _rows(studio) == [] and "wake" not in done
    assert door.status(job["job_id"])["status"] == "done"


def test_a_probe_with_no_picture_fails_honestly(studio):
    job = door.probe("avery", "TitleCard", [5], _spawn=lambda *a: 1)
    out = door.run(job["job_id"], _render_fn=lambda j: {"stills": [], "missed": {}, "error": "bundling exited 1"},
                   _arm=lambda j: pytest.fail("no wake"))
    assert out["status"] == "failed" and out["error"] == "bundling exited 1"


# ── HyperFrames through the same door ────────────

@pytest.fixture
def hf(studio):
    films = studio / "films"
    proj = films / "hf-market-day"
    proj.mkdir(parents=True)
    (proj / "hyperframes.json").write_text("{}", encoding="utf-8")
    (proj / "index.html").write_text("<html></html>", encoding="utf-8")
    launcher = studio / "hf.cmd"
    launcher.write_text("@echo off", encoding="utf-8")
    with patch.object(door, "FILMS", films), patch.object(door, "HF_CMD", launcher):
        yield proj


def _hf_start(**kw):
    return door.start("rowan", "hf-market-day", "Market Day", studio="hyperframes",
                      _spawn=lambda jid, log: 77, **kw)


def test_a_hyperframes_final_lands_in_the_projects_out_where_media_tidy_sweeps(hf):
    job = _hf_start(made_for="owner")
    assert job["studio"] == "hyperframes" and job["made_by"] == "Rowan"
    assert Path(job["out"]).parent == hf / "out"           # NOT renders/, which nothing sweeps
    assert Path(job["project_dir"]) == hf
    cmd = door._render_cmd(job)
    assert cmd[0].endswith("hf.cmd") and cmd[1] == "render" and f"--output={job['out']}" in cmd
    assert not any(c.startswith("--quality") for c in cmd)


def test_a_hyperframes_draft_is_hidden_from_the_video_sweep_and_asks_for_draft_quality(hf):
    job = _hf_start(draft=True, crf=20, concurrency=4)
    assert Path(job["out"]).parent == hf / "out" / "drafts"
    cmd = door._render_cmd(job)
    assert "--quality=draft" in cmd and "--crf=20" in cmd and "--workers=4" in cmd


def test_hyperframes_refuses_what_it_does_not_have_and_folders_that_are_not_projects(hf, studio):
    with pytest.raises(door.FilmRefused):
        _hf_start(scale=0.5)
    with pytest.raises(door.FilmRefused):
        door.plan("rowan", "hf-market-day", "x", studio="hyperframes", props_path="p.json")
    (studio / "films" / "not-a-project").mkdir()
    for bad in ("../remotion-studio", "not-a-project", "nope", "a b"):
        with pytest.raises(door.FilmRefused):
            door.plan("rowan", bad, "x", studio="hyperframes")
    with pytest.raises(door.FilmRefused):
        door.plan("rowan", "hf-market-day", "x", studio="blender")


def test_hyperframes_never_overwrites_either(hf):
    (hf / "out").mkdir()
    (hf / "out" / "market_day.mp4").write_bytes(b"already given")
    with pytest.raises(door.FilmRefused):
        _hf_start()
    assert _hf_start(version="v2")["out"].endswith("market_day_v2.mp4")


def test_a_finished_hyperframes_render_writes_a_hyperframes_receipt(hf, studio):
    job = _hf_start()
    def fake(j):  # the real _render makes the out folder first; so does this
        Path(j["out"]).parent.mkdir(parents=True, exist_ok=True)
        return _fake_render(j)
    done = door.run(job["job_id"], _render_fn=fake, _arm=lambda j: {"timer_id": 1})
    assert done["status"] == "done"
    rows = _rows(studio)
    assert rows and rows[-1]["made_by"].lower() == "rowan"
    assert "hyperframes render hf-market-day" in rows[-1]["prompt_or_source"]
    # Until "hyperframes" is in the ledger's MADE_ROADS it honestly reads "other".
    assert rows[-1]["road"] == ("hyperframes" if "hyperframes" in ledger.MADE_ROADS else "other")


def test_old_jobs_without_a_studio_still_render_as_remotion(studio):
    job, _ = _start()
    job.pop("studio", None)
    job.pop("project_dir", None)
    assert door._render_cmd(job)[1:3] == ["remotion", "render"]
