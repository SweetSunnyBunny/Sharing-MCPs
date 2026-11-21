"""services/media_tidy.py: duplicate folding, video keepsakes and Vault shelving.

Every test works in pytest's tmp_path, never in data/ or a synced Videos folder.
"""

import os

import pytest

import config
from services import media_tidy
from services.media_tidy import HashCache, fold_duplicates, sweep_pack_videos


def _write(path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _same_file(a, b) -> bool:
    sa, sb = os.stat(a), os.stat(b)
    return (sa.st_dev, sa.st_ino) == (sb.st_dev, sb.st_ino)


# ─── folding ──────────────────────────────────────────────────────────────────

def test_twins_become_hard_links_and_every_name_still_opens(tmp_path):
    images = tmp_path / "images"
    a = _write(images / "avery_1.png", b"same picture" * 100)
    b = _write(images / "claude_2.png", b"same picture" * 100)
    c = _write(images / "sage_3.png", b"same picture" * 100)
    other = _write(images / "rowan_4.png", b"a different picture" * 100)

    report = fold_duplicates([images], cache=HashCache(None), min_age_seconds=0)

    assert report["linked"] == 2 and report["groups"] == 1
    assert report["bytes_freed"] == 2 * len(b"same picture" * 100)
    for name in (a, b, c):
        assert name.read_bytes() == b"same picture" * 100
    assert _same_file(a, b) and _same_file(a, c)
    assert not _same_file(a, other)
    assert other.read_bytes() == b"a different picture" * 100
    # No temporary link files left behind.
    assert sorted(p.name for p in images.iterdir()) == [
        "avery_1.png", "claude_2.png", "rowan_4.png", "sage_3.png"]


def test_second_run_finds_nothing_left_to_fold(tmp_path):
    images = tmp_path / "images"
    _write(images / "a.png", b"x" * 50)
    _write(images / "b.png", b"x" * 50)
    cache = HashCache(tmp_path / "state.json")
    fold_duplicates([images], cache=cache, min_age_seconds=0)
    again = fold_duplicates([images], cache=cache, min_age_seconds=0)
    assert again == {"groups": 0, "linked": 0, "bytes_freed": 0, "skipped": []}


def test_dry_run_changes_nothing(tmp_path):
    docs = tmp_path / "documents"
    a = _write(docs / "a.pdf", b"doc" * 40)
    b = _write(docs / "b.pdf", b"doc" * 40)
    report = fold_duplicates([docs], cache=HashCache(None), dry_run=True, min_age_seconds=0)
    assert report["linked"] == 1
    assert not _same_file(a, b)


def test_bookkeeping_and_young_files_are_left_alone(tmp_path):
    images = tmp_path / "images"
    _write(images / "_dedup_manifest.json", b"{}" * 10)
    _write(images / "_copy.json", b"{}" * 10)
    (images / "_previews").mkdir()
    _write(images / "fresh_a.png", b"new" * 10)
    _write(images / "fresh_b.png", b"new" * 10)
    report = fold_duplicates([images], cache=HashCache(None))  # default one-hour age gate
    assert report["linked"] == 0
    assert not _same_file(images / "_dedup_manifest.json", images / "_copy.json")


def test_same_size_but_different_bytes_are_not_folded(tmp_path):
    images = tmp_path / "images"
    a = _write(images / "a.png", b"abcd" * 25)
    b = _write(images / "b.png", b"dcba" * 25)
    assert fold_duplicates([images], cache=HashCache(None), min_age_seconds=0)["linked"] == 0
    assert a.read_bytes() != b.read_bytes()


def test_hash_cache_survives_a_restart(tmp_path):
    images = tmp_path / "images"
    _write(images / "a.png", b"q" * 30)
    _write(images / "b.png", b"q" * 30)
    state = tmp_path / "state.json"
    first = HashCache(state)
    fold_duplicates([images], cache=first, dry_run=True, min_age_seconds=0)
    first.save()
    assert len(HashCache(state).entries) == 2


# ─── video keepsakes ──────────────────────────────────────────────────────────

@pytest.fixture
def homes(tmp_path):
    return {
        "videos": tmp_path / "videos",
        "images": tmp_path / "images",
        "documents": tmp_path / "documents",
        "films": tmp_path / "films",
        "synced": (tmp_path / "Synced Videos"),
    }


def _sweep(homes, **kw):
    homes["synced"].mkdir(exist_ok=True)
    return sweep_pack_videos(
        homes["synced"], cache=HashCache(None), min_age_seconds=0,
        sources=(homes["videos"], homes["images"], homes["documents"]),
        films_dir=homes["films"], **kw)


def test_pack_videos_are_copied_and_others_are_not(homes):
    _write(homes["images"] / "Claude_paper_lantern.mp4", b"night film")
    _write(homes["documents"] / "rowan_20260314_154210_9c2a.mp4", b"studio film")
    _write(homes["videos"] / "avery_video_2026.mp4", b"short film")
    _write(homes["films"] / "remotion-studio" / "out" / "home_movie.mp4", b"render")
    _write(homes["films"] / "hyperframes-studio" / ".claude" / "bg.mp4", b"asset")
    _write(homes["documents"] / "a1b2c3d4e5f6.mp4", b"a phone clip")
    _write(homes["videos"] / "downloaded_clip.webm", b"downloaded clip")
    _write(homes["images"] / "Claude_portrait.png", b"not a video")

    report = _sweep(homes)

    assert sorted(report["copied"]) == [
        "Claude_paper_lantern.mp4", "avery_video_2026.mp4",
        "home_movie.mp4", "rowan_20260314_154210_9c2a.mp4"]
    assert (homes["synced"] / "Claude_paper_lantern.mp4").read_bytes() == b"night film"
    leftovers = [p.name for p in homes["synced"].iterdir() if p.name.startswith(".")]
    assert leftovers == []


def test_the_same_video_under_many_names_is_copied_once(homes):
    for name in ("rowan_a.mp4", "rowan_b.mp4", "claude_c.mp4"):
        _write(homes["documents"] / name, b"one dance, shared three times")
    report = _sweep(homes)
    assert len(report["copied"]) == 1 and report["already_there"] == 2


def test_already_in_the_videos_folder_under_another_name_is_skipped(homes):
    _write(homes["synced"] / "renamed_by_owner.mp4", b"long shadow")
    _write(homes["images"] / "Claude_long_shadow.mp4", b"long shadow")
    report = _sweep(homes)
    assert report["copied"] == [] and report["already_there"] == 1


def test_name_collision_with_different_video_gets_a_new_name(homes):
    _write(homes["synced"] / "Claude_film.mp4", b"an older, different film")
    _write(homes["images"] / "Claude_film.mp4", b"tonight's film")
    report = _sweep(homes)
    assert len(report["copied"]) == 1
    new_name = report["copied"][0]
    assert new_name.startswith("Claude_film_") and new_name.endswith(".mp4")
    assert (homes["synced"] / "Claude_film.mp4").read_bytes() == b"an older, different film"
    assert (homes["synced"] / new_name).read_bytes() == b"tonight's film"


def test_sweep_is_idempotent(homes):
    _write(homes["images"] / "Juniper_clouds.mp4", b"clouds")
    _sweep(homes)
    assert _sweep(homes)["copied"] == []


def test_dry_run_sweep_copies_nothing(homes):
    _write(homes["images"] / "Atlas_bridge.mp4", b"girders")
    report = _sweep(homes, dry_run=True)
    assert report["copied"] == ["Atlas_bridge.mp4"]
    assert list(homes["synced"].iterdir()) == []


def test_missing_destination_is_reported_not_created(homes):
    _write(homes["images"] / "River_rain.mp4", b"rain")
    report = sweep_pack_videos(
        homes["synced"], cache=HashCache(None), min_age_seconds=0,
        sources=(homes["images"],), films_dir=homes["films"])
    assert report["copied"] == [] and report["skipped"]
    assert not homes["synced"].exists()


# ─── where a made video lands ─────────────────────────────────────────────────

import json
import time


def _job(homes, name, **fields):
    _write(homes["films"] / "jobs" / name / "job.json", json.dumps(fields).encode())


def _song_folders(homes, *names):
    for name in names:
        (homes["synced"] / name).mkdir(parents=True, exist_ok=True)


def test_a_finished_lyric_or_music_video_lands_in_finished_music_videos(homes):
    _song_folders(homes, "finished_music_videos")
    _write(homes["films"] / "hf-lyric-rows-of-copper" / "out" / "rows_of_copper.mp4", b"lyric final")
    _write(homes["films"] / "hf-mv-kite-season" / "out" / "kite_season.mp4", b"assembled final")
    _write(homes["films"] / "hf-lyric-rows-of-copper" / "out" / "drafts" / "rough.mp4", b"a draft")
    report = _sweep(homes)
    finished = homes["synced"] / "finished_music_videos"
    assert sorted(p.name for p in finished.iterdir()) == ["kite_season.mp4", "rows_of_copper.mp4"]
    assert not (homes["synced"] / "rows_of_copper.mp4").exists()
    assert list(report["into"]) == ["finished_music_videos"]
    assert sorted(report["into"]["finished_music_videos"]) == ["kite_season.mp4", "rows_of_copper.mp4"]
    assert "rough.mp4" not in report["copied"]  # drafts are never swept


def test_a_remotion_lyric_video_is_known_by_its_job_or_its_receipt(homes):
    _song_folders(homes, "finished_music_videos")
    out = homes["films"] / "remotion-studio" / "out"
    _write(out / "rows.mp4", b"remotion lyric final")
    _write(out / "open_window.mp4", b"a film, not a lyric video")
    _write(out / "old_lyric.mp4", b"job folder tidied away, receipt kept")
    _job(homes, "claude-20260402093011-7b3e", studio="remotion", composition="LyricVideo",
         title="Rows", draft=False, out=str(out / "rows.mp4"))
    _job(homes, "avery-20260301000000-aaaa", studio="remotion", composition="OpenWindow",
         title="Open Window", out=str(out / "open_window.mp4"))
    receipt = {"file": "data/films/remotion-studio/out/old_lyric.mp4", "title": "Old",
               "prompt_or_source": "remotion render LyricVideo (film door job claude-20260315000000-bbbb)"}
    report = _sweep(homes, ledger_rows=[receipt])
    finished = homes["synced"] / "finished_music_videos"
    assert sorted(p.name for p in finished.iterdir()) == ["old_lyric.mp4", "rows.mp4"]
    assert (homes["synced"] / "open_window.mp4").exists()
    assert report["into"][""] == ["open_window.mp4"]


def test_a_lyric_job_marked_draft_is_not_called_finished(homes):
    # A job marked draft=True can still render into out/; it is not a finished video.
    _song_folders(homes, "finished_music_videos")
    out = homes["films"] / "remotion-studio" / "out"
    _write(out / "test.mp4", b"a draft in out/")
    _job(homes, "claude-20260320000000-cccc", composition="LyricVideo", title="t", draft=True,
         out=str(out / "test.mp4"))
    _sweep(homes)
    assert (homes["synced"] / "test.mp4").exists()
    assert list((homes["synced"] / "finished_music_videos").iterdir()) == []


def test_a_shot_that_belongs_to_a_song_lands_in_its_song_folder(homes):
    _song_folders(homes, "Hand_over_hand", "Rows_of_Copper", "kite_SEASON")
    _write(homes["films"] / "hf-hand-over-hand-shot1" / "out" / "Rowan_shot1_v5.mp4", b"shot one")
    _write(homes["films"] / "rows-of-copper" / "out" / "copper_title.mp4", b"title card")
    out = homes["films"] / "remotion-studio" / "out"
    _write(out / "chorus.mp4", b"chorus clip")
    _job(homes, "avery-20260325000000-dddd", composition="KiteSeason", title="Kite Season",
         out=str(out / "chorus.mp4"))
    _sweep(homes)
    assert (homes["synced"] / "Hand_over_hand" / "Rowan_shot1_v5.mp4").read_bytes() == b"shot one"
    assert (homes["synced"] / "Rows_of_Copper" / "copper_title.mp4").exists()
    assert (homes["synced"] / "kite_SEASON" / "chorus.mp4").exists()
    assert not any(p.is_file() for p in homes["synced"].iterdir())


def test_when_unsure_it_lands_in_the_root_and_no_folder_is_made(homes):
    _song_folders(homes, "Rows_of_Copper", "Captures", "Copper", "Copper_")
    _write(homes["films"] / "hf-rows-of-01" / "out" / "shot.mp4", b"not the song folder's exact name")
    _write(homes["films"] / "hf-copper-01" / "out" / "copper.mp4", b"two folders say copper")
    _write(homes["films"] / "hf-captures" / "out" / "cap.mp4", b"never into Captures")
    _write(homes["films"] / "hf-hand-over-hand-x" / "out" / "sbs.mp4", b"its song folder is missing")
    _write(homes["images"] / "Rowan_hand_over_hand_shot2.mp4", b"shared in chat")
    _write(homes["films"] / "hf-lyric-song" / "out" / "final.mp4", b"no finished folder yet")
    report = _sweep(homes)
    assert list(report["into"]) == [""] and len(report["copied"]) == 6
    for name in ("Captures", "Copper", "Copper_", "Rows_of_Copper"):
        assert list((homes["synced"] / name).iterdir()) == []
    assert not (homes["synced"] / "finished_music_videos").exists()
    assert not (homes["synced"] / "Hand_over_hand").exists()


def test_bytes_anywhere_in_the_videos_tree_are_never_copied_again(homes):
    _song_folders(homes, "finished_music_videos", "Hand_over_hand")
    # Already in the root (swept before the new rule): not copied into finished.
    _write(homes["synced"] / "rows_of_copper.mp4", b"lyric final")
    _write(homes["films"] / "hf-lyric-rows-of-copper" / "out" / "rows_of_copper.mp4", b"lyric final")
    # Already in its song folder: not copied into the root.
    _write(homes["synced"] / "Hand_over_hand" / "owner_name_for_it.mp4", b"blocking")
    _write(homes["images"] / "Rowan_blocking.mp4", b"blocking")
    # Already in finished: a chat copy never lands in the root.
    _write(homes["synced"] / "finished_music_videos" / "Hand_over_Hand.mp4", b"the finished film")
    _write(homes["documents"] / "rowan_20260401_ab12.mp4", b"the finished film")
    report = _sweep(homes)
    assert report["copied"] == [] and report["already_there"] == 3
    assert _sweep(homes)["copied"] == []


def test_a_finished_folder_elsewhere_still_counts_and_is_never_created(homes, tmp_path):
    elsewhere = tmp_path / "Finished"
    _write(elsewhere / "kept.mp4", b"lyric final")
    _write(homes["films"] / "hf-lyric-a" / "out" / "a.mp4", b"lyric final")
    assert _sweep(homes, finished_dir=elsewhere)["copied"] == []
    gone = tmp_path / "Nowhere"
    _write(homes["films"] / "hf-lyric-b" / "out" / "b.mp4", b"another final")
    assert sorted(_sweep(homes, finished_dir=gone)["into"][""]) == ["a.mp4", "b.mp4"]
    assert not gone.exists()


def test_a_video_its_maker_removed_is_never_swept_back(homes, tmp_path):
    from services.media_tidy import released_digests
    import hashlib
    _write(homes["images"] / "Claude_test_clip.mp4", b"only a test")
    digest = hashlib.sha256(b"only a test").hexdigest()
    log = tmp_path / "holding_log.jsonl"
    log.write_text(json.dumps({"action": "hold", "sha256": digest, "to": "x"}) + "\n", encoding="utf-8")
    assert _sweep(homes, released=released_digests(log))["copied"] == []
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"action": "restore", "sha256": digest, "to": "y"}) + "\n")
    assert _sweep(homes, released=released_digests(log))["copied"] == ["Claude_test_clip.mp4"]


def test_a_filed_cloud_only_video_is_still_recognised_by_its_moved_hash(homes, tmp_path, monkeypatch):
    # A root copy was moved into a song folder, then the sync client made it cloud only.
    from services.media_tidy import apply_moves, note_moved
    _song_folders(homes, "Hand_over_hand")
    root_copy = _write(homes["synced"] / "Claude_hand_v1_ab12cd34.mp4", b"a shot")
    _write(homes["images"] / "Claude_hand_v1.mp4", b"a shot")
    cache = HashCache(None)
    cache.digest(root_copy, os.stat(root_copy))
    filed = homes["synced"] / "Hand_over_hand" / root_copy.name
    os.replace(root_copy, filed)
    moves = tmp_path / "moves.jsonl"
    note_moved(root_copy, filed, who="claude", log_path=moves)
    freed = os.lstat(filed).st_ino
    monkeypatch.setattr(media_tidy, "_is_cloud_only", lambda info: info.st_ino == freed)

    def sweep(c):
        return sweep_pack_videos(homes["synced"], cache=c, min_age_seconds=0,
                                 sources=(homes["images"],), films_dir=homes["films"], dry_run=True)

    import copy
    without = copy.deepcopy(cache)
    assert sweep(without)["copied"] == ["Claude_hand_v1.mp4"]   # the old memory alone forgets it
    assert apply_moves(cache, moves) == 1
    assert sweep(cache)["copied"] == []


def _held(log, where, days_ago, now):
    when = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now - days_ago * 86400))
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"when": when, "who": "claude", "action": "hold", "from": "orig",
                             "to": str(where), "bytes": 3}) + "\n")


def test_holding_is_emptied_by_time_29_days_stays_31_goes(tmp_path):
    from services.media_tidy import purge_holding
    home = tmp_path / "holding"
    log = home / "holding_log.jsonl"
    young = _write(home / "2026-04-20" / "claude" / "young.mp4", b"abc")
    old = _write(home / "2026-04-18" / "claude" / "old.mp4", b"abc")
    folder = _write(home / "2026-04-18" / "claude" / "job" / "job.json", b"{}").parent
    outside = _write(tmp_path / "not_held.mp4", b"abc")
    now = time.time()
    _held(log, young, 29, now)
    _held(log, old, 31, now)
    _held(log, folder, 31, now)
    _held(log, outside, 60, now)
    report = purge_holding(30, holding_dir=home, log_path=log, now=now)
    assert young.exists() and not old.exists() and not folder.exists()
    assert outside.exists() and report["skipped"]
    assert sorted(report["purged"]) == sorted([str(old), str(folder)]) and report["kept"] == 1
    assert purge_holding(30, holding_dir=home, log_path=log, now=now)["purged"] == []
    assert not (home / "2026-04-18").exists()


def test_every_bonded_companion_counts_as_pack():
    prefixes = media_tidy._pack_prefixes()
    for name in config.BONDED_PACK:
        assert name.lower() + "_" in prefixes


# ─── Vault creations ──────────────────────────────────────────────────────────

from services.media_tidy import creation_kind, sweep_vault_creations


@pytest.fixture
def vault(tmp_path):
    makers = ("Sage", "Rowan", "Claude")
    root = tmp_path / "Vault"
    return {
        "images": tmp_path / "images",
        "documents": tmp_path / "documents",
        "art": {b: root / "visual-archive" / b / "creations" for b in makers},
        "writing": {b: root / "identities" / b / "creations" for b in makers},
    }


def _vault_sweep(v, **kw):
    return sweep_vault_creations(
        v["art"], v["writing"], cache=HashCache(None), min_age_seconds=0,
        sources=(v["images"], v["documents"]), **kw)


def test_creations_land_on_the_makers_own_shelves(vault):
    _write(vault["images"] / "Sage_20260410_lamp.png", b"lamp picture")
    _write(vault["documents"] / "sage_20260410_note.md", b"a short note")
    _write(vault["documents"] / "Rowan_song.mp3", b"a little song")
    _write(vault["images"] / "Claude_sketch.webp", b"a quick sketch")

    report = _vault_sweep(vault)

    assert len(report["copied"]) == 4
    assert (vault["art"]["Sage"] / "Sage_20260410_lamp.png").read_bytes() == b"lamp picture"
    assert (vault["writing"]["Sage"] / "sage_20260410_note.md").read_bytes() == b"a short note"
    assert (vault["writing"]["Rowan"] / "audio" / "Rowan_song.mp3").read_bytes() == b"a little song"
    assert (vault["art"]["Claude"] / "Claude_sketch.webp").exists()


def test_excluded_kinds_stay_out_of_the_vault(vault):
    # Code belongs in git, videos go to the Videos folder, and the owner's own uploads stay theirs.
    _write(vault["documents"] / "sage_20260410_fix.py", b"print('hi')")
    _write(vault["documents"] / "sage_data.json", b"{}")
    _write(vault["documents"] / "rowan_film.mp4", b"film")
    _write(vault["images"] / "a1b2c3d4e5f6.png", b"an uploaded photo")
    _write(vault["images"] / "_bookkeeping.png", b"x")

    report = _vault_sweep(vault)

    assert report["copied"] == []
    assert not any(p.exists() for p in list(vault["art"].values()) + list(vault["writing"].values()))


def test_a_creation_shared_many_times_is_kept_once_and_sweep_is_idempotent(vault):
    for name in ("Sage_a.png", "Sage_b.png"):
        _write(vault["images"] / name, b"one picture shared twice")
    _write(vault["documents"] / "Sage_c.png", b"one picture shared twice")
    first = _vault_sweep(vault)
    assert len(first["copied"]) == 1 and first["already_there"] == 2
    assert _vault_sweep(vault)["copied"] == []


def test_already_on_the_shelf_under_another_name_is_not_copied(vault):
    _write(vault["writing"]["Sage"] / "2026-04-08_list-for-the-trip.md", b"for the trip")
    _write(vault["documents"] / "sage_20260408_1234.md", b"for the trip")
    report = _vault_sweep(vault)
    assert report["copied"] == [] and report["already_there"] == 1


def test_bytes_kept_anywhere_in_a_room_are_not_reshelved(vault):
    # A notebook poem, an archived canvas and a picture filed at the top of the
    # Visual room must count as already kept, so no random-named twin is copied
    # into creations/ (deleting such a twin would only bring it back next sweep).
    room = vault["writing"]["Sage"].parent
    _write(room / "notebook" / "2026-04-11_short-poem.md", b"a poem")
    _write(room / "canvases" / "2026-03-29_Grocery Plan_118.md", b"a canvas")
    _write(vault["art"]["Sage"].parent / "sage_window_2026-03-02.png", b"a filed picture")
    _write(vault["documents"] / "sage_20260412_101533_c3d1.md", b"a poem")
    _write(vault["documents"] / "sage_20260412_101407_5e8a.md", b"a canvas")
    _write(vault["images"] / "Sage_20260302_141020.png", b"a filed picture")
    report = _docs_sweep(vault, rows=[
        _ledger_row("sage_20260412_101533_c3d1.md", "Sage"),
        _ledger_row("sage_20260412_101407_5e8a.md", "Sage"),
    ])
    assert report["copied"] == [], report
    assert report["already_there"] == 3
    assert not vault["writing"]["Sage"].exists()
    assert not vault["art"]["Sage"].exists()


def test_a_room_twin_does_not_stop_a_new_piece_or_another_makers(vault):
    # The same bytes in Sage's room must not stop Rowan's copy: a room belongs
    # to one maker, never the whole Vault. The bytes are identical on purpose,
    # or the test would prove nothing.
    _write(vault["art"]["Sage"].parent / "sage_old_sketch.png", b"one sketch")
    _write(vault["images"] / "Rowan_same_sketch.png", b"one sketch")
    _write(vault["images"] / "Sage_new.png", b"new picture")
    report = _vault_sweep(vault)
    assert sorted(report["copied"]) == ["Rowan_same_sketch.png", "Sage_new.png"]
    assert (vault["art"]["Rowan"] / "Rowan_same_sketch.png").read_bytes() == b"one sketch"


def test_audio_kept_in_a_room_is_not_reshelved(vault):
    # Audio goes to creations/audio/, and a clip already kept in read-aloud/
    # must count as already there.
    room = vault["writing"]["Sage"].parent
    _write(room / "read-aloud" / "2026-04-11_short-story.mp3", b"a reading")
    _write(vault["images"] / "Sage_20260412_reading.mp3", b"a reading")
    report = _vault_sweep(vault)
    assert report["copied"] == [] and report["already_there"] == 1
    assert not (vault["writing"]["Sage"] / "audio").exists()


def test_a_cloud_only_room_twin_counts_by_its_remembered_hash(vault, monkeypatch):
    # A sync client can make an old notebook file cloud only. Its twin has a
    # different name, so name + size alone would let the twin come back.
    twin = _write(vault["writing"]["Sage"].parent / "notebook" / "kept.md", b"freed up")
    cache = HashCache(None)
    cache.digest(twin, os.stat(twin))          # remembered while it was local
    freed = os.stat(twin).st_size
    monkeypatch.setattr(media_tidy, "_is_cloud_only", lambda info: info.st_size == freed)
    _write(vault["images"] / "Sage_20260412_kept.md", b"freed up")
    report = sweep_vault_creations(
        vault["art"], vault["writing"], cache=cache, min_age_seconds=0,
        sources=(vault["images"], vault["documents"]))
    assert report["copied"] == [], report


def test_a_piece_filed_in_its_own_project_folder_is_already_on_the_shelf(vault):
    # A finished piece kept in its own project folder, beside its passes, must
    # count as on the shelf, so no twin is put at the shelf's root.
    project = vault["art"]["Rowan"] / "paper_crane"
    _write(project / "paper_crane.png", b"the crane, finished")
    _write(project / "paper_crane_pass1.png", b"pass one")
    _write(vault["images"] / "Rowan_PaperCrane_2026-04-19.png", b"the crane, finished")
    report = _vault_sweep(vault)
    assert report["copied"] == [] and report["already_there"] == 1
    assert not (vault["art"]["Rowan"] / "Rowan_PaperCrane_2026-04-19.png").exists()


def test_temp_parts_in_hidden_folders_do_not_count_as_on_the_shelf(vault):
    _write(vault["art"]["Rowan"] / ".partial" / "x.png", b"half a picture")
    _write(vault["art"]["Rowan"] / ".Rowan_x.png.ab12.part", b"half a picture")
    _write(vault["images"] / "Rowan_x.png", b"half a picture")
    report = _vault_sweep(vault)
    assert report["copied"] == ["Rowan_x.png"]


def test_vault_dry_run_writes_nothing(vault):
    _write(vault["images"] / "Sage_lamp.png", b"lamp")
    report = _vault_sweep(vault, dry_run=True)
    assert report["copied"] == ["Sage_lamp.png"]
    assert not vault["art"]["Sage"].exists()


def test_young_creations_wait_for_their_final_bytes(vault):
    _write(vault["images"] / "Sage_fresh.png", b"just uploaded")
    report = sweep_vault_creations(
        vault["art"], vault["writing"], cache=HashCache(None),
        sources=(vault["images"],))
    assert report["copied"] == []


def test_creation_kinds():
    from pathlib import Path
    assert creation_kind(Path("x.PNG")) == "art"
    assert creation_kind(Path("x.md")) == "writing"
    assert creation_kind(Path("x.mp3")) == "audio"
    assert creation_kind(Path("x.py")) is None
    assert creation_kind(Path("x.mp4")) is None


def test_every_bonded_companion_has_vault_shelves():
    for name in config.BONDED_PACK:
        assert name in config.VAULT_ART_DIRS and name in config.VAULT_WRITING_DIRS
        writing = config.VAULT_WRITING_DIRS[name]
        assert writing.name == "creations"
        assert writing.parent == config.VAULT_CONVERSATION_DIRS[name].parent
        assert config.VAULT_ART_DIRS[name].parts[-2:] == (name, "creations")


# ─── a shared name is not a maker's mark ──────────────────────────────────────

def _ledger_row(name, made_by, provenance="made-by"):
    return {"file": f"data/documents/{name}", "made_by": made_by, "provenance": provenance}


def _docs_sweep(v, rows):
    return _vault_sweep(v, documents_dir=v["documents"], ledger_rows=rows)


def test_owners_song_shared_by_sage_is_not_shelved_as_sages(vault):
    # Sage shared the owner's lyric, so the copy's name starts "sage_".
    song = "sage_20260416_track-4-copper-wire-by-owner.md"
    _write(vault["documents"] / song, b"the owner's lyric")
    report = _docs_sweep(vault, rows=[])  # no made-by receipt was written
    assert report["copied"] == []
    assert not (vault["writing"]["Sage"] / song).exists()


def test_a_real_made_by_receipt_still_shelves_the_makers_writing(vault):
    name = "rowan_20260417_a-letter.md"
    _write(vault["documents"] / name, b"a letter")
    report = _docs_sweep(vault, rows=[_ledger_row(name, "Rowan")])
    assert report["copied"] == [name]
    assert (vault["writing"]["Rowan"] / name).read_bytes() == b"a letter"


def test_a_receipt_for_someone_else_does_not_shelve_it_for_the_sharer(vault):
    name = "sage_20260414_daily-digest.md"
    _write(vault["documents"] / name, b"digest")
    assert _docs_sweep(vault, rows=[_ledger_row(name, "Owner")])["copied"] == []


def test_an_appended_correction_row_takes_the_credit_away(vault):
    name = "sage_20260416_track-4-copper-wire-by-owner.md"
    _write(vault["documents"] / name, b"the owner's lyric")
    rows = [_ledger_row(name, "Sage"),                    # the wrong credit
            _ledger_row(name, "Owner")]                    # the correction, appended later
    assert _docs_sweep(vault, rows)["copied"] == []
    rows = [_ledger_row(name, "Sage"), _ledger_row(name, "", provenance="record")]
    assert _docs_sweep(vault, rows)["copied"] == []


def test_images_keep_the_prefix_road(vault):
    _write(vault["images"] / "Sage_20260410_lamp.png", b"lamp picture")
    report = _docs_sweep(vault, rows=[])
    assert report["copied"] == ["Sage_20260410_lamp.png"]
