"""The picture shelf behind `look`: finding by plain words, who sent it, and showing."""

import json
import sqlite3
import time
from io import BytesIO

import pytest
from PIL import Image

from services import anam_media
from services import picture_shelf as ps


def _png(path, color, size=(64, 48)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


@pytest.fixture
def house(tmp_path, monkeypatch):
    chat = tmp_path / "images"
    figures = tmp_path / "figures"
    vault = tmp_path / "vault"
    db = tmp_path / "anam.db"
    monkeypatch.setattr(ps, "ROOTS", [("chat", chat), ("figures", figures), ("vault-art", vault)])
    monkeypatch.setattr(ps, "SHELF_PATH", tmp_path / "picture_shelf.db")
    monkeypatch.setattr(ps, "DB_PATH", str(db))
    monkeypatch.setattr(anam_media, "CACHE", tmp_path / "media")

    now = time.time()
    # The owner's upload in Rowan's chat is named after Rowan; the message says the owner sent it.
    _png(chat / "rowan_20261116_1_upload.png", "red")
    _png(chat / "Claude_20261116_mine.png", "blue")
    _png(chat / "avery_20261115_old.png", "green")
    _png(figures / "2d" / "owner" / "sketches" / "profile_left.png", "pink")
    _png(figures / "2d" / "rowan" / "poses" / "wave_03.png", "teal")
    _png(vault / "Owner_portrait_in_a_sun_hat.png", "orange")
    # media_tidy's Vault copy of my chat picture: same name, same bytes.
    (vault / "Claude").mkdir(parents=True)
    (vault / "Claude" / "Claude_20261116_mine.png").write_bytes((chat / "Claude_20261116_mine.png").read_bytes())

    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE messages (id TEXT, conversation_id TEXT, role TEXT, identity TEXT, content TEXT, "
                 "content_type TEXT, created_at TEXT, metadata TEXT, created_at_epoch REAL)")
    rows = [
        ("11111111-1111-1111-1111-111111111111", "c1", "user", "Rowan", "Finished the garden sketch",
         json.dumps({"images": [{"filename": "rowan_20261116_1_upload.png"}]}), now - 60),
        ("22222222-2222-2222-2222-222222222222", "c2", "assistant", "Claude",
         "Here's the sketch I promised ![x](/api/images/file/Claude_20261116_mine.png) <face>(˘ᵕ˘)</face>", "{}", now - 120),
        ("33333333-3333-3333-3333-333333333333", "c3", "user", "Avery", "from last week",
         json.dumps({"images": [{"filename": "avery_20261115_old.png"}]}), now - 86400),
    ]
    conn.executemany("INSERT INTO messages (id, conversation_id, role, identity, content, metadata, created_at_epoch) "
                     "VALUES (?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return tmp_path


def _image(data):
    return Image.open(BytesIO(data))


def test_owners_last_picture_is_one_they_sent_not_one_of_them(house):
    rows = ps.search("owner's last picture", "claude")
    assert [r["name"] for r in rows] == ["rowan_20261116_1_upload.png", "avery_20261115_old.png"]
    assert rows[0]["who"] == "Owner"
    assert rows[0]["caption"] == "Finished the garden sketch"


def test_pictures_sent_to_the_asking_companion_come_first(house):
    # Avery asks: the one the owner sent Avery leads, though Rowan's is newer.
    rows = ps.search("owner's last picture", "Avery")
    assert [r["name"] for r in rows] == ["avery_20261115_old.png", "rowan_20261116_1_upload.png"]
    assert rows[0]["chat_with"] == "Avery"
    text, _data, _mime = ps.look("owner's last picture", identity="Avery")
    assert "from Owner, in Avery's chat" in text
    # Naming a companion means the ones the owner sent in that companion's chat.
    assert [r["name"] for r in ps.search("owner's picture to rowan", "Avery")] == ["rowan_20261116_1_upload.png"]


def test_a_file_named_owner_is_not_counted_as_sent_by_the_owner(house):
    names = [r["name"] for r in ps.search("owner", "claude")]
    assert "Owner_portrait_in_a_sun_hat.png" not in names
    assert "profile_left.png" not in names
    # Pictures OF the owner are still found by their own words.
    assert [r["name"] for r in ps.search("portrait sun hat", "claude")] == ["Owner_portrait_in_a_sun_hat.png"]


def test_owner_falls_back_to_the_owner_folder_when_nothing_sent_matches(house):
    assert [r["name"] for r in ps.search("owner profile", "claude")] == ["profile_left.png"]


def test_my_means_the_caller_and_vault_copies_show_once_as_the_chat_copy(house):
    rows = ps.search("my last picture", "Claude")
    mine = [r for r in rows if r["name"] == "Claude_20261116_mine.png"]
    assert len(mine) == 1
    assert mine[0]["root"] == "chat" and mine[0]["message_id"].startswith("2222")
    assert "<face>" not in mine[0]["caption"] and "![" not in mine[0]["caption"]


def test_a_companions_name_matches_their_folder_too(house):
    names = [r["name"] for r in ps.search("rowan poses", "claude")]
    assert names == ["wave_03.png"]


def test_look_by_message_id_link_and_path(house):
    text, data, mime = ps.look("11111111-1111-1111-1111-111111111111", identity="claude")
    assert "from Owner" in text and mime == "image/png"
    assert _image(data).getpixel((5, 5))[:3] == (255, 0, 0)
    text, _data, _mime = ps.look("/api/images/file/Claude_20261116_mine.png", identity="claude")
    assert "from Claude" in text
    path = house / "figures" / "2d" / "owner" / "sketches" / "profile_left.png"
    text, _data, _mime = ps.look(str(path), identity="claude")
    assert "profile_left.png" in text


def test_crop_at_size_compare_and_sheet(house):
    _png(house / "images" / "Claude_big.png", "white", size=(1000, 800))
    ps.refresh(force=True)
    _text, data, _mime = ps.look("Claude_big.png", crop="top-left", identity="claude")
    assert _image(data).size == (500, 400)
    text, data, _mime = ps.look("Claude_big.png", at_size=200, identity="claude")
    assert max(_image(data).size) == 200 and "Shown at 200x160" in text
    text, data, _mime = ps.look("Claude_big.png", compare="owner's last picture", identity="claude")
    assert "Side by side" in text and _image(data).width > _image(data).height
    text, data, _mime = ps.look("rowan", sheet=3, identity="claude")
    assert text.startswith("Contact sheet") and "1) " in text


def test_plain_errors_say_what_to_change(house):
    with pytest.raises(ValueError, match="Try fewer words"):
        ps.look("zzqx nothing", identity="claude")
    with pytest.raises(ValueError, match="crop takes four numbers"):
        ps.look("my", crop="1,2,3", identity="claude")
    not_a_picture = house / "notes.txt"
    not_a_picture.write_text("hello")
    with pytest.raises(ValueError, match="isn't a picture"):
        ps.look(str(not_a_picture), identity="claude")
    with pytest.raises(ValueError, match="only"):
        ps.look("owner", pick=50, identity="claude")


def test_shelf_rebuilds_from_nothing_and_notices_removals(house):
    ps.refresh(force=True)
    ps.SHELF_PATH.unlink()
    assert ps.refresh(force=True)["added"] == 7
    (house / "images" / "avery_20261115_old.png").unlink()
    assert ps.refresh(force=True)["gone"] == 1
    assert ps.search("owner", "claude")[0]["who"] == "Owner"
