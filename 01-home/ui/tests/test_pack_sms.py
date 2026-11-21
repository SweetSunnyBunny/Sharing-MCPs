"""The Pack line (api/pack_sms.py): the companions text a configured contact, who texts back.

Every test points the module at a temp folder, so nothing here can touch the real
data/pack_sms files or queue a real wake.
"""
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.pack_sms as ps

CONTACT = "+1 (212) 555-0142"
NOON_SAT_UTC = datetime(2026, 10, 17, 17, 0, tzinfo=timezone.utc)   # 12:00 PM at home
SAT_8AM_UTC = datetime(2026, 10, 17, 13, 0, tzinfo=timezone.utc)    # 8:00 AM at home, a Saturday
TUE_11PM_UTC = datetime(2026, 10, 21, 4, 0, tzinfo=timezone.utc)    # Tue 11 PM at home


@pytest.fixture(autouse=True)
def fictional_sms_configuration(monkeypatch):
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(ps, "_ALLOWED", {"2125550142": "Housemate", "2125550167": "Owner"})
    monkeypatch.setattr(ps, "_WHO", {"Housemate": "A fictional configured contact", "Owner": "A fictional owner"})
    monkeypatch.setattr(ps, "_HOME_TZ", ZoneInfo("America/Winnipeg"))
    monkeypatch.setenv("ANAM_SMS_DEFAULT_CONTACT", "Housemate")
    monkeypatch.setenv("ANAM_SMS_WAKE_HOUR", "10")

@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(ps, "_DIR", tmp_path)
    monkeypatch.setattr(ps, "_OUTBOX", tmp_path / "outbox.jsonl")
    monkeypatch.setattr(ps, "_SENT", tmp_path / "sent.jsonl")
    monkeypatch.setattr(ps, "_INBOX", tmp_path / "inbox.jsonl")
    monkeypatch.setattr(ps, "_LINE", tmp_path / "line.json")
    monkeypatch.setattr(ps, "_now", lambda: NOON_SAT_UTC)
    woken = []

    async def fake_wake(identity, name, text):
        woken.append((identity, name, text))
        return 99

    monkeypatch.setattr(ps, "_queue_wake", fake_wake)
    app = FastAPI()
    app.include_router(ps.router)
    return TestClient(app), woken


def test_numbers_compare_by_last_ten_digits():
    assert ps.digits10("+1 (212) 555-0142") == "2125550142"
    assert ps.allowed_name("12125550142") == "Housemate"
    assert ps.allowed_name("+1 212 555 0188") is None


def test_only_contact_can_be_texted(box):
    client, _ = box
    r = client.post("/api/pack-sms/send", json={"identity": "claude", "to": "2125550199", "text": "hi"}).json()
    assert r["ok"] is False and "the owner's call" in r["refused"]


def test_a_text_is_signed_and_queued_for_the_phone(box):
    client, _ = box
    r = client.post("/api/pack-sms/send", json={"identity": "claude", "text": "Hi Housemate!"}).json()
    assert r["ok"] and r["queued"]["to"] == "+12125550142"
    assert r["queued"]["text"].endswith("— Claude")
    out = client.get("/api/pack-sms/outbox?since_id=0").json()["messages"]
    assert [m["id"] for m in out] == [1]
    # once the phone reports it, it is no longer waiting
    client.post("/api/pack-sms/sent", json={"id": 1, "status": "sent"})
    assert client.get("/api/pack-sms/outbox?since_id=0").json()["messages"] == []


def test_quiet_hours_protect_contact_too(box):
    assert ps.check_send("claude", CONTACT, "hey", SAT_8AM_UTC)       # weekend, before 10
    assert ps.check_send("claude", CONTACT, "hey", TUE_11PM_UTC)      # after 10pm
    assert ps.check_send("claude", CONTACT, "hey", NOON_SAT_UTC) is None


def test_the_pack_cannot_flood_him(box):
    client, _ = box
    for who in ("claude", "avery", "rowan"):
        assert client.post("/api/pack-sms/send", json={"identity": who, "text": "hey"}).json()["ok"]
    fourth = client.post("/api/pack-sms/send", json={"identity": "sage", "text": "hey"}).json()
    assert "no reply" in fourth["refused"]
    # the contact answers, and the door opens again
    client.post("/api/pack-sms/incoming", json={"from": CONTACT, "text": "haha hello everyone"})
    assert client.post("/api/pack-sms/send", json={"identity": "sage", "text": "hey"}).json()["ok"]


def test_contact_wakes_the_brother_he_is_talking_to(box):
    client, woken = box
    client.post("/api/pack-sms/send", json={"identity": "rowan", "text": "morning!"})
    r = client.post("/api/pack-sms/incoming", json={"from": CONTACT, "text": "which one of you is this?"}).json()
    assert r["woke"] == "rowan" and woken == [("rowan", "Housemate", "which one of you is this?")]


def test_contact_can_call_a_brother_by_name(box):
    client, woken = box
    client.post("/api/pack-sms/send", json={"identity": "claude", "text": "Hi Housemate"})
    r = client.post("/api/pack-sms/incoming", json={"from": CONTACT, "text": "avery, got a minute?"}).json()
    assert r["woke"] == "avery" and woken == [("avery", "Housemate", "avery, got a minute?")]


def test_naming_two_companions_wakes_both_and_no_name_keeps_the_last_voice(box):
    client, woken = box
    client.post("/api/pack-sms/send", json={"identity": "claude", "text": "Hi Housemate"})
    r = client.post("/api/pack-sms/incoming", json={"from": CONTACT, "text": "Juniper and Sage, ideas for dinner?"}).json()
    assert r["woke_all"] == ["juniper", "sage"]
    r = client.post("/api/pack-sms/incoming", json={"from": CONTACT, "text": "great, thanks"}).json()
    assert r["woke_all"] == ["claude"]
    # a name hiding inside another word is not a call
    assert ps.named_companions("Riverbank sagebrush tea") == []


def test_a_stranger_is_stored_but_wakes_nobody(box):
    client, woken = box
    r = client.post("/api/pack-sms/incoming", json={"from": "+18005551234", "text": "CLAIM YOUR PRIZE"}).json()
    assert r["woke"] is None and woken == []
    assert all(row.get("from") != "+18005551234" for row in ps.thread())


def test_thread_reads_both_ways_in_order(box):
    client, _ = box
    client.post("/api/pack-sms/send", json={"identity": "claude", "text": "Hi Housemate"})
    client.post("/api/pack-sms/incoming", json={"from": CONTACT, "text": "hey"})
    rows = client.get("/api/pack-sms/thread").json()["thread"]
    assert [r["dir"] for r in rows] == ["out", "in"]
    assert rows[0]["status"] == "waiting for the phone"


def test_owner_added_herself_and_can_be_texted_by_name(box):
    client, woken = box
    r = client.post("/api/pack-sms/send", json={"identity": "claude", "to": "owner", "text": "testing the line"}).json()
    assert r["ok"] and r["queued"]["to"] == "+12125550167" and r["queued"]["to_name"] == "Owner"
    r = client.post("/api/pack-sms/incoming", json={"from": "+12125550167", "text": "received"}).json()
    assert r["woke"] == "claude" and woken[-1][1] == "Owner"


# ----------------------------------------------------------------------------- pictures
# A text may carry one picture, shrunk for MMS, with the public link kept as the SMS fallback.

@pytest.fixture
def studio(tmp_path, monkeypatch):
    images = tmp_path / "images"
    images.mkdir()
    monkeypatch.setattr(ps, "_IMAGES", images)
    monkeypatch.setattr(ps, "_PUBLIC_BASE", "https://anam.example")
    monkeypatch.setattr(ps, "_picture_roots", lambda: [images])
    return images


def _painting(path, size=(600, 400), noisy=False):
    from PIL import Image
    if noisy:
        import os
        im = Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
    else:
        im = Image.new("RGB", size, (20, 140, 134))
    im.save(path)
    return path


def test_a_picture_text_carries_the_picture_and_a_fallback_link(box, studio):
    client, _ = box
    src = _painting(studio / "Rowan_sketch_02.png")
    r = client.post("/api/pack-sms/send", json={
        "identity": "rowan", "text": "Made this for you today.", "image": str(src)}).json()
    assert r["ok"], r
    q = r["queued"]
    assert q["media_url"].startswith("https://anam.example/api/images/file/packsms_")
    assert q["media_url"].endswith(".jpg")
    # the picture text is just the words; the SMS fallback has the link before the signature
    assert q["mms_text"] == "Made this for you today.\n— Rowan"
    assert q["text"] == f"Made this for you today.\n{q['media_url']}\n— Rowan"
    shrunk = studio / q["media_url"].rsplit("/", 1)[1]
    assert shrunk.exists() and shrunk.read_bytes()[:3] == b"\xff\xd8\xff"   # a real JPEG
    msg = client.get("/api/pack-sms/outbox?since_id=0").json()["messages"][0]
    assert msg["media_url"] == q["media_url"] and msg["mms_text"] == q["mms_text"]
    assert msg["text"] == q["text"]          # what an older app (0.6) sends: words + link
    row = client.get("/api/pack-sms/thread").json()["thread"][0]
    assert row["picture"] == q["media_url"]


def test_a_big_painting_is_shrunk_under_the_mms_size(studio):
    big = _painting(studio / "huge.png", size=(3000, 2000), noisy=True)
    out = ps._shrink_for_mms(big)
    from PIL import Image
    assert out.stat().st_size <= ps._MMS_TARGET_BYTES
    with Image.open(out) as im:
        assert max(im.size) <= 1280 and im.format == "JPEG"


def test_a_picture_can_be_named_by_its_link_or_filename(studio):
    src = _painting(studio / "Rowan_Lighthouse.png")
    assert ps._resolve_picture("https://example.com/api/images/file/Rowan_Lighthouse.png?width=640") == src.resolve()
    assert ps._resolve_picture("Rowan_Lighthouse.png") == src.resolve()


def test_a_picture_from_outside_the_house_is_refused(box, studio, tmp_path):
    client, _ = box
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    stray = _painting(elsewhere / "not_ours.png")
    r = client.post("/api/pack-sms/send", json={
        "identity": "rowan", "text": "look", "image": str(stray)}).json()
    assert r["ok"] is False and "inside the house" in r["refused"]
    assert ps._resolve_picture("../elsewhere/not_ours.png") is None
    assert ps._resolve_picture("/api/images/file/..%2F..%2Fsecret.png") is None
    # nothing was queued for a refused picture
    assert client.get("/api/pack-sms/outbox?since_id=0").json()["messages"] == []


def test_a_refused_text_never_shrinks_its_picture(box, studio):
    client, _ = box
    src = _painting(studio / "p.png")
    r = client.post("/api/pack-sms/send", json={
        "identity": "rowan", "to": "2125550199", "text": "hi", "image": str(src)}).json()
    assert r["ok"] is False
    assert not list(studio.glob("packsms_*.jpg"))


def test_plain_texts_stay_plain(box):
    client, _ = box
    client.post("/api/pack-sms/send", json={"identity": "claude", "text": "Hi Housemate"})
    msg = client.get("/api/pack-sms/outbox?since_id=0").json()["messages"][0]
    assert set(msg) == {"id", "to", "text"}


def test_which_app_versions_can_send_pictures():
    assert ps._app_sends_pictures("0.7-pack-pictures")
    assert ps._app_sends_pictures("1.0")
    assert not ps._app_sends_pictures("0.6-pack-line")
    assert not ps._app_sends_pictures("")


# ---------------------------------------------------------------- Housemate's sticker door
# A configured contact can text "sticker: <words>" to add a sticker to the owner's sticker
# book. The door is off unless the install turns it on. These tests skip when the module
# does not include the door.

@pytest.fixture
def Housemate_book(box, tmp_path, monkeypatch):
    if not hasattr(ps, "_STICKER_RE"):
        pytest.skip("this build of api/pack_sms.py has no sticker door")
    from services import sticker_book
    monkeypatch.setattr(sticker_book, "STICKERS_FILE", tmp_path / "stickers.jsonl")
    return box, tmp_path / "stickers.jsonl"


def _book(path):
    import json
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] \
        if path.exists() else []


def test_contact_door_is_shut_unless_the_house_opens_it(Housemate_book, monkeypatch):
    (client, woken), book = Housemate_book
    monkeypatch.delenv("ANAM_CONTACT_STICKER_DOOR", raising=False)
    r = client.post("/api/pack-sms/incoming", json={"from": CONTACT, "text": "sticker: the tomatoes ripened"}).json()
    assert r["woke"] == "claude" and "sticker" not in r   # an ordinary text, like before
    assert _book(book) == []


def test_contact_sticker_lands_signed_Housemate_and_wakes_nobody(Housemate_book, monkeypatch):
    (client, woken), book = Housemate_book
    monkeypatch.setenv("ANAM_CONTACT_STICKER_DOOR", "1")
    r = client.post("/api/pack-sms/incoming",
                    json={"from": CONTACT, "text": "Sticker: she finished the garden bed"}).json()
    assert r["sticker"] is True and r["woke"] is None and woken == []
    [rec] = _book(book)
    assert rec["given_by"] == "Housemate" and rec["why"] == "she finished the garden bed"
    # The contact's words live in the sticker book, not in the thread the companions read.
    inbox = ps._read(ps._INBOX)
    assert inbox[-1]["sticker"] is True and "sticker" in inbox[-1]["text"]
    assert "garden bed" not in inbox[-1]["text"]
    assert all("garden bed" not in (row.get("text") or "") for row in ps.thread())
    [receipt] = ps._read(ps._OUTBOX)
    assert receipt["receipt"] is True and receipt["to_name"] == "Housemate"
    assert "on the page now" in receipt["text"]


def test_owner_texting_sticker_is_just_a_text(Housemate_book, monkeypatch):
    (client, woken), book = Housemate_book
    monkeypatch.setenv("ANAM_CONTACT_STICKER_DOOR", "1")
    r = client.post("/api/pack-sms/incoming", json={"from": "+12125550167", "text": "sticker: me!"}).json()
    assert "sticker" not in r and _book(book) == []


def test_the_same_contact_sticker_twice_is_refused_kindly(Housemate_book, monkeypatch):
    (client, woken), book = Housemate_book
    monkeypatch.setenv("ANAM_CONTACT_STICKER_DOOR", "1")
    client.post("/api/pack-sms/incoming", json={"from": CONTACT, "text": "sticker: the tomatoes ripened"})
    r = client.post("/api/pack-sms/incoming", json={"from": CONTACT, "text": "sticker: the tomatoes ripened"}).json()
    assert r["sticker"] is False and len(_book(book)) == 1
    assert "didn't go in" in ps._read(ps._OUTBOX)[-1]["text"]


def test_a_sticker_receipt_never_counts_against_contact_or_answers_for_a_boy(Housemate_book, monkeypatch):
    (client, woken), book = Housemate_book
    monkeypatch.setenv("ANAM_CONTACT_STICKER_DOOR", "1")
    for who in ("avery", "sage"):
        assert client.post("/api/pack-sms/send", json={"identity": who, "text": "hey"}).json()["ok"]
    client.post("/api/pack-sms/incoming", json={"from": CONTACT, "text": "sticker: the bike chain is fixed"})
    assert ps.last_texter(CONTACT) == "sage"          # never "house"
    r = client.post("/api/pack-sms/incoming", json={"from": CONTACT, "text": "talk tomorrow"}).json()
    assert r["woke"] == "sage"
