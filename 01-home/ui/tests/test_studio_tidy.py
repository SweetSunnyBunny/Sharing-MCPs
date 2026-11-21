"""services/studio_tidy.py: each identity sees, files and clears away only its own leftovers.

Every test works in pytest's tmp_path, never in the real data folder or Videos folder.
"""

import asyncio
import json
import os
import time
from pathlib import Path

import pytest

from services import media_tidy as mt
from services import studio_tidy as st


def _write(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _old(path: Path, days: float) -> Path:
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))
    return path


@pytest.fixture
def house(tmp_path, monkeypatch):
    data = tmp_path / "data"
    videos = tmp_path / "Media" / "Videos"
    homes = {
        "data": data, "work": data / "studio" / "work", "songs": data / "studio" / "songs",
        "films": data / "films", "jobs": data / "films" / "jobs", "videos": videos,
        "finished": videos / "finished_music_videos", "holding": data / "studio" / "holding",
    }
    homes["log"] = homes["holding"] / "holding_log.jsonl"
    homes["moves"] = data / "media_tidy_moves.jsonl"
    homes["state"] = data / "media_tidy_state.json"
    for key in ("work", "films", "jobs", "finished"):
        homes[key].mkdir(parents=True, exist_ok=True)
    for folder in ("Blue_Hour", "Tin_Roof_Rain", "Captures"):
        (videos / folder).mkdir(parents=True)
    for name, key in (("WORK", "work"), ("SONGS", "songs"), ("FILMS", "films"), ("JOBS", "jobs"),
                      ("VIDEOS", "videos"), ("FINISHED", "finished"), ("HOLDING", "holding"),
                      ("HOLDING_LOG", "log"), ("MOVES_LOG", "moves"), ("STATE_PATH", "state"),
                      ("DATA_DIR", "data")):
        monkeypatch.setattr(st, name, homes[key])
    return homes


def _job(h, job_id, **fields):
    fields.setdefault("status", "done")
    _write(h["jobs"] / job_id / "job.json", json.dumps({"job_id": job_id, **fields}).encode())
    return h["jobs"] / job_id


def _paths(listing, group):
    return [Path(i["path"]).name for i in listing["groups"].get(group, {}).get("shown", [])]


def _cache_with(h, *paths):
    """A saved hash cache that knows these files, as the 15-minute sweep would."""
    cache = mt.HashCache(h["state"])
    for p in paths:
        cache.digest(p, os.lstat(p))
    cache.save()


# ─── list ─────────────────────────────────────────────────────────────────────

def test_list_shows_only_his_things_and_says_so(house):
    _write(house["work"] / "claude" / "cuts" / "trim_a.mp4", b"a cut")
    _write(house["work"] / "rowan" / "stickers" / "s.png", b"not his")
    _write(house["films"] / "remotion-studio" / "out" / "drafts" / "rough.mp4", b"his draft")
    _write(house["films"] / "remotion-studio" / "out" / "drafts" / "theirs.mp4", b"avery's draft")
    _job(house, "claude-20250310091500-0a01", out=str(house["films"] / "remotion-studio" / "out" / "drafts" / "rough.mp4"),
         made_by="Claude", composition="LyricVideo")
    _job(house, "avery-20250311142000-0a02", out=str(house["films"] / "remotion-studio" / "out" / "drafts" / "theirs.mp4"),
         made_by="Avery", composition="HarbourTitles")
    _write(house["videos"] / "Claude_tide_pool.mp4", b"his video")
    _write(house["videos"] / "Rowan_kites.mp4", b"rowan's")
    _write(house["videos"] / "Owner_garden.mp4", b"the owner's")
    _write(house["videos"] / "5f0e2a9b7c31.mp4", b"an upload")
    _write(house["videos"] / "Blue_Hour" / "Claude_shot.mp4", b"in a song folder")

    listing = st.studio_tidy("claude", house=st._House(ledger_rows=[]))

    assert listing["who"] == "Claude"
    assert _paths(listing, "work") == ["trim_a.mp4"]
    assert _paths(listing, "drafts") == ["rough.mp4"]
    assert _paths(listing, "videos") == ["Claude_tide_pool.mp4"]
    assert listing["total"]["count"] == 3
    assert "not the whole folder" in listing["not_listed"]
    assert listing["next_step"]


def test_a_receipt_makes_an_unnamed_root_video_his_and_a_gift_is_file_only(house):
    film = _write(house["videos"] / "paper_lanterns.mp4", b"paper lanterns")
    plain = _write(house["videos"] / "three_bells.mp4", b"three bells")
    hers = _write(house["videos"] / "Owner_made_this.mp4", b"same bytes as a receipt")
    _cache_with(house, film, plain, hers)
    import hashlib
    rows = [
        {"file": "data/films/remotion-studio/out/paper_lanterns.mp4", "sha256": hashlib.sha256(b"paper lanterns").hexdigest(),
         "made_by": "Avery", "provenance": "given-to", "to": "owner"},
        {"file": "data/films/remotion-studio/out/three_bells.mp4", "sha256": hashlib.sha256(b"three bells").hexdigest(),
         "made_by": "Avery", "provenance": "made-by"},
        {"file": "data/x.mp4", "sha256": hashlib.sha256(b"same bytes as a receipt").hexdigest(),
         "made_by": "Avery", "provenance": "made-by"},
    ]
    listing = st.studio_tidy("avery", house=st._House(ledger_rows=rows))
    shown = {Path(i["path"]).name: i for i in listing["groups"]["videos"]["shown"]}
    assert sorted(shown) == ["paper_lanterns.mp4", "three_bells.mp4"]   # the owner's name wins over a receipt
    assert shown["paper_lanterns.mp4"]["can"] == "file" and "owner" in shown["paper_lanterns.mp4"]["why"]
    assert shown["three_bells.mp4"]["can"] == "file or remove"
    assert st.studio_tidy("claude", house=st._House(ledger_rows=rows))["groups"] == {}


def test_projects_are_removable_only_when_a_record_proves_whose(house):
    proven = house["films"] / "hf-lyric-tin-roof-rain-test"
    _write(proven / "index.html", b"<html>")
    _job(house, "claude-20250312103000-0a03", studio="hyperframes", composition=proven.name, made_by="Claude",
         out=str(proven / "out" / "drafts" / "t.mp4"))
    named = house["films"] / "hf-blue-hour-chorus"
    _write(named / "out" / "Claude_chorus.mp4", b"named only")
    shared = house["films"] / "hf-shared-table"
    _write(shared / "index.html", b"<html>")
    _job(house, "claude-20250313120000-0a04", studio="hyperframes", composition=shared.name, made_by="Claude",
         out=str(shared / "out" / "a.mp4"))
    _job(house, "rowan-20250313121500-0a05", studio="hyperframes", composition=shared.name, made_by="Rowan",
         out=str(shared / "out" / "b.mp4"))
    _write(house["films"] / "hf-tin-roof-01" / "index.html", b"nobody's record")
    listing = st.studio_tidy("claude", house=st._House(ledger_rows=[]))
    cans = {Path(i["path"]).name: i["can"] for i in listing["groups"]["projects"]["shown"]}
    assert cans == {proven.name: "remove", named.name: "look", shared.name: "look"}


def test_song_caches_are_look_only(house):
    cache = _write(house["songs"] / "tin_roof_rain-41c07a2e" / "song.lines.json", b"{}").parent
    _job(house, "claude-20250314083000-0a06", kind="song_prepare", made_by="Claude", cache=str(cache))
    listing = st.studio_tidy("claude", house=st._House(ledger_rows=[]))
    item = listing["groups"]["songs"]["shown"][0]
    assert item["can"] == "look" and "shared" in item["why"]
    tried = st.studio_tidy("claude", action="remove", items=[item["path"]], house=st._House(ledger_rows=[]))
    assert tried["done"] == [] and "shared" in tried["refused"][0]["why"]
    assert cache.is_dir()


def test_old_finished_job_folders_are_listed_and_running_ones_never(house):
    _job(house, "claude-20250102000000-0a07", made_by="Claude", finished_at="2025-01-02T00:00:00+00:00")
    _job(house, "claude-20250315000000-0a08", made_by="Claude",
         finished_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    _job(house, "claude-20250103000000-0a09", made_by="Claude", status="rendering",
         created_at="2025-01-03T00:00:00+00:00")
    _job(house, "avery-20250102000000-0a10", made_by="Avery", finished_at="2025-01-02T00:00:00+00:00")
    listing = st.studio_tidy("claude", house=st._House(ledger_rows=[]))
    assert _paths(listing, "jobs") == ["claude-20250102000000-0a07"]


def test_older_than_days_filters_and_a_big_group_is_capped_newest_last(house):
    for n in range(30):
        _old(_write(house["videos"] / f"Claude_clip_{n:02d}.mp4", b"x" * (n + 1)), days=n)
    listing = st.studio_tidy("claude", house=st._House(ledger_rows=[]))
    group = listing["groups"]["videos"]
    assert group["count"] == 30 and len(group["shown"]) == 20 and group["more"] == 10
    ages = [i["age_days"] for i in group["shown"]]
    assert ages == sorted(ages, reverse=True)          # newest last
    assert "Claude_clip_29.mp4" in _paths(listing, "videos")   # biggest and oldest both kept
    old = st.studio_tidy("claude", older_than_days=25, house=st._House(ledger_rows=[]))
    assert old["groups"]["videos"]["count"] == 5


def test_suggestions_point_at_a_song_folder_finished_or_a_test(house):
    _write(house["videos"] / "Claude_blue_hour_shot2.mp4", b"a")
    _write(house["videos"] / "Claude_lighthouse_proof.mp4", b"b")
    _write(house["videos"] / "Claude_sunrise_FINAL.mp4", b"c")
    twin = _write(house["videos"] / "Claude_tin_roof.mp4", b"the finished film")
    kept = _write(house["finished"] / "Tin_Roof.mp4", b"the finished film")
    _cache_with(house, twin, kept)
    listing = st.studio_tidy("claude", house=st._House(ledger_rows=[]))
    said = {Path(i["path"]).name: i["suggest"] for i in listing["groups"]["videos"]["shown"]}
    assert said["Claude_blue_hour_shot2.mp4"] == "song:Blue_Hour"
    assert said["Claude_lighthouse_proof.mp4"] == "a test: remove?"
    assert said["Claude_sunrise_FINAL.mp4"].startswith("finished")
    assert said["Claude_tin_roof.mp4"].startswith("a twin of finished_music_videos")


def test_only_known_identities_and_only_their_own(house):
    with pytest.raises(st.TidyRefused):
        st.studio_tidy("stranger")
    with pytest.raises(st.TidyRefused, match="your own"):
        st.studio_tidy("claude", what="rowan")
    with pytest.raises(st.TidyRefused, match="action"):
        st.studio_tidy("claude", action="delete", items=["x"])
    with pytest.raises(st.TidyRefused, match="exact paths"):
        st.studio_tidy("claude", action="remove")


# ─── file ─────────────────────────────────────────────────────────────────────

def test_file_moves_his_root_video_into_finished_or_a_song_folder(house):
    a = _write(house["videos"] / "Claude_tin_roof_rain_final.mp4", b"final")
    b = _write(house["videos"] / "Claude_blue_hour_shot2.mp4", b"shot")
    done = st.studio_tidy("claude", action="file", items=[str(a)], to="finished", house=st._House(ledger_rows=[]))
    assert done["done"] and (house["finished"] / a.name).read_bytes() == b"final" and not a.exists()
    done = st.studio_tidy("claude", action="file", items=[str(b)], to="song:Blue Hour",
                          house=st._House(ledger_rows=[]))
    assert (house["videos"] / "Blue_Hour" / b.name).exists()
    moves = [json.loads(line) for line in house["moves"].read_text(encoding="utf-8").splitlines()]
    assert [Path(m["to"]).parent.name for m in moves] == ["finished_music_videos", "Blue_Hour"]
    assert "next_step" in done


def test_file_never_overwrites_never_makes_a_folder_and_never_takes_others(house):
    a = _write(house["videos"] / "Claude_x.mp4", b"mine")
    _write(house["finished"] / "Claude_x.mp4", b"already there")
    theirs = _write(house["videos"] / "Rowan_y.mp4", b"his")
    done = st.studio_tidy("claude", action="file", items=[str(a), str(theirs)], to="finished",
                          house=st._House(ledger_rows=[]))
    assert done["done"] == [] and len(done["refused"]) == 2
    assert (house["finished"] / "Claude_x.mp4").read_bytes() == b"already there" and a.exists()
    assert theirs.exists()
    for to in ("song:Never Made", "song:Captures", "Videos", "song:"):
        with pytest.raises(st.TidyRefused):
            st.studio_tidy("claude", action="file", items=[str(a)], to=to, house=st._House(ledger_rows=[]))
    assert not (house["videos"] / "Never_Made").exists()


def test_a_filed_video_is_not_swept_back_into_the_root(house, monkeypatch):
    # The sweep's own copy was named with a digest suffix, so the name alone can't find it again.
    source = _write(house["data"] / "images" / "Claude_hour_v1.mp4", b"a shot")
    root_copy = _write(house["videos"] / "Claude_hour_v1_ab12cd34.mp4", b"a shot")
    _cache_with(house, root_copy)
    st.studio_tidy("claude", action="file", items=[str(root_copy)], to="song:Blue_Hour",
                   house=st._House(ledger_rows=[]))
    filed = house["videos"] / "Blue_Hour" / root_copy.name
    freed = os.lstat(filed).st_ino
    monkeypatch.setattr(mt, "_is_cloud_only", lambda info: info.st_ino == freed)  # the cloud sync freed it up
    cache = mt.HashCache(house["state"])
    assert mt.apply_moves(cache, house["moves"]) == 1
    report = mt.sweep_pack_videos(house["videos"], cache=cache, min_age_seconds=0, dry_run=True,
                                  sources=(source.parent,), films_dir=house["films"])
    assert report["copied"] == []


# ─── remove / restore / holding ───────────────────────────────────────────────

def test_remove_holds_things_outside_the_videos_folder_and_logs_each(house):
    work = _write(house["work"] / "claude" / "cuts" / "trim.mp4", b"cut")
    draft = _write(house["films"] / "remotion-studio" / "out" / "drafts" / "rough.mp4", b"draft")
    _job(house, "claude-20250310091500-0a01", made_by="Claude", out=str(draft))
    video = _write(house["videos"] / "Claude_harbour_test.mp4", b"a test")
    done = st.studio_tidy("claude", action="remove", items=[str(work), str(draft), str(video)],
                          house=st._House(ledger_rows=[]))
    assert len(done["done"]) == 3 and done["refused"] == []
    assert not work.exists() and not draft.exists() and not video.exists()
    rows = [json.loads(line) for line in house["log"].read_text(encoding="utf-8").splitlines()]
    assert [r["action"] for r in rows] == ["hold"] * 3 and all(r["who"] == "Claude" for r in rows)
    for row in rows:
        held = Path(row["to"])
        assert held.exists() and st._under(held, house["holding"]) and not st._under(held, house["videos"])
        assert set(row) >= {"when", "who", "from", "to", "bytes"}
    assert "sha256" in rows[2]
    assert "30 days" in done["next_step"]


def test_a_removed_video_is_never_swept_back(house):
    source = _write(house["data"] / "images" / "Claude_harbour_test.mp4", b"a test")
    video = _write(house["videos"] / "Claude_harbour_test.mp4", b"a test")
    st.studio_tidy("claude", action="remove", items=[str(video)], house=st._House(ledger_rows=[]))
    report = mt.sweep_pack_videos(house["videos"], cache=mt.HashCache(None), min_age_seconds=0, dry_run=True,
                                  sources=(source.parent,), films_dir=house["films"],
                                  released=mt.released_digests(house["log"]))
    assert report["copied"] == []


def test_what_belongs_to_the_owner_is_never_taken(house, monkeypatch):
    finished = _write(house["finished"] / "Claude_final.mp4", b"a finished film")
    ref = _write(house["videos"] / "Blue_Hour" / "references" / "Claude_ref.mp4", b"ref")
    lyric = _write(house["work"] / "claude" / "words" / "tin_roof_lyrics.md", b"words")
    gift_final = _write(house["films"] / "remotion-studio" / "out" / "the_present.mp4", b"gift")
    _job(house, "claude-20250316164500-0a11", made_by="Claude", made_for="owner", out=str(gift_final))
    hold_all = [str(finished), str(ref), str(lyric), str(gift_final)]
    done = st.studio_tidy("claude", action="remove", items=hold_all, house=st._House(ledger_rows=[]))
    assert done["done"] == [] and len(done["refused"]) == 4
    assert all(Path(p).exists() for p in hold_all)
    h = st._House(ledger_rows=[])
    assert "the owner's once given" in st._never(finished, h)
    assert "references" in st._never(ref, h)
    assert "lyrics" in st._never(lyric, h)
    assert "made for owner" in st._never(gift_final, h)
    # a cloud-only root video is never pulled down just to be held
    cloud = _write(house["videos"] / "Claude_cloud.mp4", b"in the cloud")
    monkeypatch.setattr(mt, "_is_cloud_only", lambda info: info.st_size == len(b"in the cloud"))
    done = st.studio_tidy("claude", action="remove", items=[str(cloud)], house=st._House(ledger_rows=[]))
    assert done["done"] == [] and cloud.exists()


def test_restore_puts_it_back_and_refuses_when_something_is_there(house):
    a = _write(house["work"] / "claude" / "cuts" / "a.mp4", b"a")
    b = _write(house["work"] / "claude" / "cuts" / "b.mp4", b"b")
    held = st.studio_tidy("claude", action="remove", items=[str(a), str(b)], house=st._House(ledger_rows=[]))
    listing = st.studio_tidy("claude", house=st._House(ledger_rows=[]))
    assert sorted(_paths(listing, "holding")) == ["a.mp4", "b.mp4"]
    assert "holding" not in leftover_groups(listing)
    back = st.studio_tidy("claude", action="restore", items=[held["done"][0]["to"]])
    assert back["done"] and a.read_bytes() == b"a"
    _write(b, b"something new")
    again = st.studio_tidy("claude", action="restore", items=[str(b)])
    assert again["done"] == [] and "nothing was overwritten" in again["refused"][0]["why"]
    assert st.studio_tidy("rowan", action="restore", items=[held["done"][1]["to"]])["done"] == []


def leftover_groups(listing):
    return {k for k, g in listing["groups"].items() if k != "holding" and g["count"]}


def test_held_things_go_by_time_and_a_purged_video_still_never_comes_back(house):
    source = _write(house["data"] / "images" / "Claude_test.mp4", b"test bytes")
    video = _write(house["videos"] / "Claude_test.mp4", b"test bytes")
    st.studio_tidy("claude", action="remove", items=[str(video)], house=st._House(ledger_rows=[]))
    held = st._held_rows("claude")
    assert len(held) == 1
    assert st.purge_holding(30)["purged"] == []                          # today: kept
    later = time.time() + 31 * 86400
    gone = mt.purge_holding(30, holding_dir=house["holding"], log_path=house["log"], now=later)
    assert len(gone["purged"]) == 1 and not Path(next(iter(held))).exists()
    assert st._held_rows("claude") == {}
    report = mt.sweep_pack_videos(house["videos"], cache=mt.HashCache(None), min_age_seconds=0, dry_run=True,
                                  sources=(source.parent,), films_dir=house["films"],
                                  released=mt.released_digests(house["log"]))
    assert report["copied"] == []


# ─── "every so often": the line a nudge could carry ───────────────────────────

def test_leftover_line_counts_without_touching_anything():
    listing = {"groups": {"videos": {"count": 3, "mb": 12.5, "shown": [{"can": "file or remove"}] * 3},
                          "projects": {"count": 2, "mb": 40.0, "shown": [{"can": "look"}] * 2},
                          "holding": {"count": 4, "mb": 9.0, "shown": []}}}
    assert st.leftover_counts(listing) == {"count": 5, "mb": 52.5, "removable_shown": 3, "held": 4}
    line = st.leftover_line(listing)
    assert "5 leftover" in line and "52.5 MB" in line and "studio_tidy" in line
    assert st.leftover_line({"groups": {}}).startswith("Nothing")


# ─── the tool ─────────────────────────────────────────────────────────────────

def test_the_tool_registers_as_studio_tidy_with_identity_first():
    from fastmcp import FastMCP
    mcp = FastMCP("t")
    st.register(mcp)
    tools = asyncio.run(mcp.get_tools())
    tool = tools["studio_tidy"]
    assert list(tool.parameters["properties"])[0] == "identity"
    assert "Words we reach for:" in tool.description[:600]
    assert tool.description.startswith("TIDY UP MY FILES")
    # `what` only ever took "mine", so it is no longer a parameter
    assert "what" not in tool.parameters["properties"]


def test_a_gift_named_for_the_owner_is_listed_file_only_and_the_act_agrees(house):
    gift = _write(house["videos"] / "Claude_snow_globe_for_owner.mp4", b"a gift")
    test = _write(house["videos"] / "Claude_pond_test.mp4", b"a test")
    h = st._House(ledger_rows=[])
    shown = {Path(i["path"]).name: i for i in st.studio_tidy("claude", house=h)["groups"]["videos"]["shown"]}
    assert shown["Claude_snow_globe_for_owner.mp4"]["can"] == "file"
    assert shown["Claude_snow_globe_for_owner.mp4"]["why"] == "made for the owner: file it, never remove it"
    assert shown["Claude_pond_test.mp4"]["can"] == "file or remove"
    done = st.studio_tidy("claude", action="remove", items=[str(gift), str(test)], house=st._House(ledger_rows=[]))
    assert [Path(d["path"]).name for d in done["done"]] == ["Claude_pond_test.mp4"]
    assert done["refused"][0]["why"] == "made for the owner: file it, never remove it" and gift.is_file()


def test_the_list_never_offers_a_removal_the_act_would_refuse(house):
    # a work folder that holds a lyrics file: _never refuses it, so the list must not say "remove"
    _write(house["work"] / "claude" / "scripts" / "harbour" / "harbour_lyrics.md", b"words")
    _write(house["work"] / "claude" / "cuts" / "trim.mp4", b"a cut")
    h = st._House(ledger_rows=[])
    listing = st.studio_tidy("claude", house=h)
    for group, g in listing["groups"].items():
        for item in g["shown"]:
            if "remove" in item["can"]:
                assert st._never(Path(item["path"]), h) == "", item["path"]
    work = {Path(i["path"]).name: i for i in listing["groups"]["work"]["shown"]}
    assert work["harbour"]["can"] == "look" and "lyrics" in work["harbour"]["why"]
    assert work["trim.mp4"]["can"] == "remove"
