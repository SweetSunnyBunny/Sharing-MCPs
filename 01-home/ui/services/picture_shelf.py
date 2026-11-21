"""The picture shelf and the `look` tool: find a picture by plain words and see it."""

# ANAM GUIDE: THE PICTURE SHELF (`look`)
# What: One read-only tool, `look`, that FINDS a picture and hands back the
#       picture itself: by plain words ("owner's last picture", "sage's newest
#       sketch"), a path, a chat image link, a chat message id, or a web/Discord
#       image link. It can crop, show it at phone size, put pictures side by
#       side, or lay out a small contact sheet of the newest matches.
# Called by: scripts/anam_context_mcp.py (the `look` tool).
# Edit here when: a new picture folder should be findable (ROOTS), or a new
#       way of naming a picture should be understood (_resolve).
#
# Why: seeing a picture is already a tool (Read, and anam_view_image). The shell
# work is all AROUND the seeing: finding which folder, the newest file, a
# companion's latest frame, the owner's last upload; cropping and shrinking to
# check art; side-by-side before/afters; links that have to be downloaded
# first. This does those, so nobody has to dig through folders by hand.
#
# The shelf is scaffolding, never the memory (plain formats rule):
# data/picture_shelf.db is plain SQLite rebuilt from the folders and from
# anam.db's messages. Delete it and the next look rebuilds it. Pictures are
# never moved, edited or copied; previews go through services/anam_media.py
# (24-hour cache, size-capped).
#
# Who made a chat picture comes from the message it rode in on: role "user"
# means the owner sent it, whatever the file is named (uploads are named after
# the companion the owner was talking to). Outside chat, `who` is only filled when the file
# name starts with a name; otherwise plain words still match the folder path.

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont, ImageOps

from config import DATA_DIR, DB_PATH, TIMEZONE

ANAM_ROOT = Path(__file__).resolve().parents[1]
SHELF_PATH = Path(DATA_DIR) / "picture_shelf.db"
_HOME = Path(os.path.expanduser("~"))

# (label, folder). A missing folder is skipped quietly. The chat folder must stay
# first (chat attribution and bare file names use ROOTS[0]). Add your own picture
# folders here, for example ("my-art", _HOME / "Pictures" / "Art").
ROOTS: list[tuple[str, Path]] = [
    ("chat", Path(DATA_DIR) / "images"),
    ("screenshots", Path(DATA_DIR) / "screenshots"),
    ("world-feed-art", Path(DATA_DIR) / "world-feed-art"),
    ("films", Path(DATA_DIR) / "films"),
]
EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
_SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv"}
NAMES = ["owner", "atlas", "avery", "claude", "ember", "juniper", "river", "rowan", "sage"]
_OWNER_WORDS = {"owner", "owners"}
_ME_WORDS = {"my", "mine", "me", "i", "myself"}
_FILLER = {"newest", "latest", "last", "recent", "most", "the", "a", "an", "from", "by", "of",
           "picture", "pictures", "pic", "pics", "image", "images", "photo", "photos", "one",
           "show", "see", "look", "at", "please", "that", "this", "sent", "made", "drew", "to", "for",
           "in", "with", "on", "gave", "send", "shared", "chat", "and", "just", "today"}
REFRESH_SECONDS = 120
MAX_DOWNLOAD = 25 * 1024 * 1024
MAX_SHOWN = 12
_lock = threading.RLock()


# ── the shelf ──────────────────────────────────────────────────────────────

SCHEMA = "2"   # bump to rebuild every shelf from the folders (it is only an index)


def _connect() -> sqlite3.Connection:
    SHELF_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(SHELF_PATH), timeout=10)
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    if _meta(conn, "schema") != SCHEMA:
        conn.execute("DROP TABLE IF EXISTS pictures")
        conn.execute("DELETE FROM meta")
        _set_meta(conn, "schema", SCHEMA)
        conn.commit()
    conn.execute("""CREATE TABLE IF NOT EXISTS pictures (
        path TEXT PRIMARY KEY, root TEXT, name TEXT, mtime REAL, bytes INTEGER,
        who TEXT DEFAULT '', caption TEXT DEFAULT '', message_id TEXT DEFAULT '',
        conversation_id TEXT DEFAULT '', said_at REAL DEFAULT 0, chat_with TEXT DEFAULT '')""")
    conn.execute("CREATE INDEX IF NOT EXISTS pictures_when ON pictures (mtime)")
    conn.execute("CREATE INDEX IF NOT EXISTS pictures_message ON pictures (message_id)")
    return conn


def _meta(conn, key, default=""):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def _set_meta(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, str(value)))


def _walk(root: Path):
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name not in _SKIP_DIRS:
                                stack.append(Path(entry.path))
                        elif os.path.splitext(entry.name)[1].lower() in EXTENSIONS:
                            st = entry.stat()
                            yield entry.path, st.st_mtime, st.st_size
                    except OSError:
                        continue
        except OSError:
            continue


def _name_who(filename: str) -> str:
    # A file that starts with a companion's name was made by that companion.
    # "Owner_..." files are made ABOUT the owner (a portrait or rig), so only a
    # chat message says the owner sent one.
    head = re.split(r"[_\-. ]", filename, 1)[0].lower()
    return head.capitalize() if head in NAMES and head != "owner" else ""


def _plain(text: str, limit: int = 220) -> str:
    text = re.sub(r"<(\w+)[^>]*>.*?</\1>", " ", text or "", flags=re.S)   # voice/face/orb tags
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)                     # markdown images
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + ("..." if len(text) > limit else "")


def _chat_attribution(conn: sqlite3.Connection, images_dir: Path) -> None:
    """Who sent each chat picture, and what was said with it, from anam.db."""
    since = float(_meta(conn, "messages_epoch", "0") or 0)
    try:
        src = sqlite3.connect(f"file:{Path(DB_PATH).as_posix()}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return
    newest = since
    try:
        rows = src.execute(
            "SELECT id, conversation_id, role, identity, content, metadata, created_at_epoch FROM messages "
            "WHERE created_at_epoch > ? AND (metadata LIKE '%\"images\"%' OR content LIKE '%/api/images/file/%') "
            "ORDER BY created_at_epoch", (since,)).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        src.close()
    for mid, cid, role, identity, content, metadata, epoch in rows:
        names: list[str] = []
        try:
            for image in (json.loads(metadata or "{}") or {}).get("images") or []:
                if isinstance(image, dict) and image.get("filename"):
                    names.append(str(image["filename"]))
        except (ValueError, TypeError, AttributeError):
            pass
        names += re.findall(r"/api/images/file/([\w.\-]+\.(?:png|jpe?g|webp|gif|bmp))", content or "", re.I)
        who = "Owner" if role == "user" else (identity or "").capitalize()
        for name in dict.fromkeys(names):
            path = os.path.join(str(images_dir), os.path.basename(name))
            conn.execute(
                "UPDATE pictures SET who=?, caption=?, message_id=?, conversation_id=?, said_at=?, chat_with=? "
                "WHERE path=? AND (message_id='' OR said_at>=?)",
                (who, _plain(content), mid, cid or "", float(epoch or 0), (identity or "").capitalize(),
                 path, float(epoch or 0)))
        newest = max(newest, float(epoch or 0))
    _set_meta(conn, "messages_epoch", newest)


def refresh(force: bool = False) -> dict[str, int]:
    """Bring the shelf up to date with the folders (cheap; runs at most every 2 minutes)."""
    with _lock:
        conn = _connect()
        try:
            if not force and time.time() - float(_meta(conn, "refreshed", "0") or 0) < REFRESH_SECONDS:
                return {"refreshed": 0}
            known = {p: (m, b) for p, m, b in conn.execute("SELECT path, mtime, bytes FROM pictures")}
            seen: set[str] = set()
            added = changed = 0
            for label, root in ROOTS:
                if not root.is_dir():
                    continue
                # Resolve the folder ONCE. Resolving each file opens it on Windows,
                # which dominates the build time on a large picture collection.
                for path, mtime, size in _walk(root.resolve()):
                    seen.add(path)
                    old = known.get(path)
                    if old is None:
                        name = os.path.basename(path)
                        conn.execute("INSERT INTO pictures (path, root, name, mtime, bytes, who) VALUES (?,?,?,?,?,?)",
                                     (path, label, name, mtime, size, _name_who(name)))
                        added += 1
                    elif old != (mtime, size):
                        conn.execute("UPDATE pictures SET mtime=?, bytes=? WHERE path=?", (mtime, size, path))
                        changed += 1
            gone = [p for p in known if p not in seen]
            conn.executemany("DELETE FROM pictures WHERE path=?", [(p,) for p in gone])
            _chat_attribution(conn, ROOTS[0][1].resolve())
            _set_meta(conn, "refreshed", time.time())
            conn.commit()
            return {"added": added, "changed": changed, "gone": len(gone)}
        finally:
            conn.close()


# ── finding ────────────────────────────────────────────────────────────────

_ROW = "path, root, name, mtime, bytes, who, caption, message_id, conversation_id, said_at, chat_with"


def _as_dict(row) -> dict[str, Any]:
    keys = [k.strip() for k in _ROW.split(",")]
    return dict(zip(keys, row))


def _words(what: str) -> list[str]:
    words = []
    for word in re.split(r"[\s,;]+", what.lower()):
        word = re.sub(r"['’]s$", "", word.strip(".!?\"()[]"))
        word = word.strip("'’")
        if word:
            words.append(word)
    return words


def search(what: str, identity: str = "", limit: int = MAX_SHOWN) -> list[dict[str, Any]]:
    """Newest pictures matching plain words. Name words match who made it OR the folder path."""
    refresh()
    who_any: set[str] = set()
    need: list[str] = []
    for word in _words(what):
        if word in _OWNER_WORDS:
            who_any.add("owner")
        elif word in _ME_WORDS:
            if identity:
                who_any.add(identity.lower())
        elif word in NAMES:
            who_any.add(word)
        elif word not in _FILLER:
            need.append(word)
    limit = max(1, min(int(limit), 50))
    if "owner" in who_any:
        # "The owner's picture" means one the owner SENT. Only if the owner sent
        # nothing that matches do folders named for the owner (pictures OF them) count.
        companions = sorted(who_any - {"owner"})
        if companions:   # "owner's picture to rowan": the ones the owner sent in that chat
            rows = _query(["lower(who)='owner'", "(" + " OR ".join("lower(chat_with)=?" for _ in companions) + ")"],
                          companions, need, limit)
        else:
            # A companion asking for "the owner's last picture" nearly always means
            # the one sent to that companion. Those first, then ones the owner sent
            # to anyone (pictures shared one-to-one may be seen by other companions).
            mine = (_query(["lower(who)='owner'", "lower(chat_with)=?"], [identity.lower()], need, limit)
                    if identity else [])
            rest = _query(["lower(who)='owner'"], [], need, limit)
            seen = {r["path"] for r in mine}
            rows = (mine + [r for r in rest if r["path"] not in seen])[:limit]
        if rows:
            return rows
        who_any = {"owner", *companions} if not companions else set(companions)
    ors, args = [], []
    for name in sorted(who_any):
        ors.append("(lower(who)=? OR (who='' AND lower(path) LIKE ?))")
        args += [name, f"%{name}%"]
    return _query(["(" + " OR ".join(ors) + ")"] if ors else [], args, need, limit)


def _query(clauses: list[str], args: list[Any], need: list[str], limit: int) -> list[dict[str, Any]]:
    clauses, args = list(clauses), list(args)
    for word in need:
        clauses.append("(lower(path) LIKE ? OR lower(caption) LIKE ?)")
        args += [f"%{word}%", f"%{word}%"]
    sql = (f"SELECT {_ROW} FROM pictures" + (" WHERE " + " AND ".join(clauses) if clauses else "")
           + " ORDER BY CASE WHEN said_at > 0 THEN said_at ELSE mtime END DESC, path LIMIT ?")
    with _lock:
        conn = _connect()
        try:
            rows = [_as_dict(r) for r in conn.execute(sql, (*args, limit * 3))]
        finally:
            conn.close()
    # The same picture often lives twice: in chat and as media_tidy's archive copy.
    # Show it once, as the chat copy (it knows who sent it and what was said).
    kept: dict[tuple[str, int], int] = {}
    out: list[dict[str, Any]] = []
    for row in rows:
        key = (row["name"].lower(), row["bytes"])
        if key in kept:
            if row["message_id"] and not out[kept[key]]["message_id"]:
                out[kept[key]] = row
            continue
        kept[key] = len(out)
        out.append(row)
    return out[:limit]


def _row_for(path: str) -> dict[str, Any]:
    with _lock:
        conn = _connect()
        try:
            row = conn.execute(f"SELECT {_ROW} FROM pictures WHERE path=?", (path,)).fetchone()
        finally:
            conn.close()
    if row:
        return _as_dict(row)
    p = Path(path)
    st = p.stat()
    return {"path": path, "root": "", "name": p.name, "mtime": st.st_mtime, "bytes": st.st_size,
            "who": _name_who(p.name), "caption": "", "message_id": "", "conversation_id": "", "said_at": 0}


def _by_message(message_id: str) -> list[dict[str, Any]]:
    refresh()
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(f"SELECT {_ROW} FROM pictures WHERE message_id=? ORDER BY path",
                                (message_id,)).fetchall()
        finally:
            conn.close()
    return [_as_dict(r) for r in rows]


def _fetch_url(url: str) -> tuple[bytes, dict[str, Any]]:
    import httpx
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Anam-look/1.0 (a home picture viewer)",
               "Accept": "image/*,*/*;q=0.5"}
    try:
        with httpx.Client(timeout=25, follow_redirects=True, trust_env=False) as client:
            with client.stream("GET", url, headers=headers) as response:
                if response.is_error:
                    hint = (" A Discord picture link expires after a while: read the message again for a "
                            "fresh one." if "discord" in url.lower() else "")
                    raise ValueError(f"That link answered {response.status_code}; nothing was shown.{hint}")
                data = bytearray()
                for chunk in response.iter_bytes():
                    data += chunk
                    if len(data) > MAX_DOWNLOAD:
                        raise ValueError("That link is larger than 25 MB; nothing was shown.")
    except httpx.HTTPError as exc:
        raise ValueError(f"Couldn't reach that link ({type(exc).__name__}); nothing was shown.") from None
    short = re.sub(r"\?.*$", "", url)
    return bytes(data), {"path": url, "root": "web", "name": short.rsplit("/", 1)[-1], "mtime": 0,
                         "bytes": len(data), "who": "", "caption": "", "message_id": "", "conversation_id": "",
                         "said_at": 0}


def _resolve(what: str, identity: str = "") -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(the pictures to show, other matches). Raises ValueError with a plain-words reason."""
    what = (what or "").strip().strip('"').strip("'")
    if not what:
        raise ValueError("Say what to look at: plain words (\"owner's last picture\", \"sage's newest sketch\"), "
                         "a path, a chat image link, a chat message id, or an image web link.")
    if re.match(r"https?://", what, re.I):
        if re.match(r"https?://(localhost|127\.0\.0\.1)[:/]", what, re.I) or "/api/images/file/" in what:
            name = what.split("/api/images/file/", 1)[-1].split("?", 1)[0]
            path = ROOTS[0][1] / Path(name).name
            if path.is_file():
                return [_row_for(str(path.resolve()))], []
        return [{"url": what}], []
    if "/api/images/file/" in what:
        path = ROOTS[0][1] / Path(what.split("/api/images/file/", 1)[1].split("?", 1)[0]).name
        if path.is_file():
            return [_row_for(str(path.resolve()))], []
        raise ValueError(f"No chat picture named {path.name} in data/images.")
    if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", what, re.I):
        rows = _by_message(what.lower())
        if rows:
            return rows[:MAX_SHOWN], []
        raise ValueError("That message id has no pictures on the shelf (it may have none, "
                         "or it is newer than two minutes; try again shortly).")
    candidate = Path(os.path.expandvars(os.path.expanduser(what)))
    if not candidate.is_absolute():
        candidate = ANAM_ROOT / candidate
    if candidate.is_file():
        return [_row_for(str(candidate.resolve()))], []
    if candidate.is_dir():
        newest = sorted(_walk(candidate), key=lambda item: -item[1])[:MAX_SHOWN]
        rows = [_row_for(str(Path(p).resolve())) for p, _m, _b in newest]
        if rows:
            return rows[:1], rows[1:MAX_SHOWN]
        raise ValueError(f"No pictures in {candidate}.")
    bare = ROOTS[0][1] / Path(what).name
    if re.search(r"\.(png|jpe?g|webp|gif|bmp)$", what, re.I) and bare.is_file():
        return [_row_for(str(bare.resolve()))], []
    rows = search(what, identity, MAX_SHOWN)
    if not rows:
        raise ValueError(f"Nothing on the picture shelf matches \"{what}\". Name words (owner, rowan, my) match "
                         "who sent it or the folder; other words must appear in the file's path or what was said "
                         "with it. Try fewer words.")
    return rows[:1], rows[1:]


# ── showing ────────────────────────────────────────────────────────────────

_NAMED_CROPS = {
    "top": (0, 0, 1, .5), "bottom": (0, .5, 1, 1), "left": (0, 0, .5, 1), "right": (.5, 0, 1, 1),
    "middle": (.25, .25, .75, .75), "center": (.25, .25, .75, .75), "centre": (.25, .25, .75, .75),
    "top-left": (0, 0, .5, .5), "top-right": (.5, 0, 1, .5),
    "bottom-left": (0, .5, .5, 1), "bottom-right": (.5, .5, 1, 1),
}


def _crop_box(crop: str, width: int, height: int) -> tuple[int, int, int, int]:
    text = (crop or "").strip().lower().replace(" ", "-")
    if text in _NAMED_CROPS:
        nums = _NAMED_CROPS[text]
    else:
        try:
            nums = tuple(float(x) for x in re.split(r"[,\s]+", crop.strip()) if x)
        except ValueError:
            nums = ()
        if len(nums) != 4:
            raise ValueError("crop takes four numbers \"left,top,right,bottom\" (pixels, or 0-1 fractions), "
                             "or a word: " + ", ".join(sorted(_NAMED_CROPS)) + ".")
    if all(0 <= n <= 1 for n in nums):
        nums = (nums[0] * width, nums[1] * height, nums[2] * width, nums[3] * height)
    left, top, right, bottom = (int(round(n)) for n in nums)
    left, top = max(0, left), max(0, top)
    right, bottom = min(width, right), min(height, bottom)
    if right - left < 2 or bottom - top < 2:
        raise ValueError(f"That crop is empty inside a {width}x{height} picture.")
    return left, top, right, bottom


def _open(data: bytes) -> Image.Image:
    from PIL import UnidentifiedImageError
    try:
        opened = Image.open(BytesIO(data))
    except UnidentifiedImageError:
        raise ValueError("That isn't a picture I can open (png, jpg, webp, gif or bmp).") from None
    with opened:
        if opened.width * opened.height > 50_000_000:
            raise ValueError("That picture is over 50 million pixels.")
        return ImageOps.exif_transpose(opened).convert("RGBA").copy()


def _read(row: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
    if "url" in row:
        return _fetch_url(row["url"])
    path = Path(row["path"])
    if path.stat().st_size > 50 * 1024 * 1024:
        raise ValueError(f"{path.name} is over 50 MB.")
    return path.read_bytes(), row


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _flat(image: Image.Image) -> Image.Image:
    if image.mode == "RGBA" and image.getextrema()[3][0] < 255:
        base = Image.new("RGBA", image.size, (40, 40, 44, 255))
        base.alpha_composite(image)
        image = base
    return image.convert("RGB")


def _labelled_row(images: list[Image.Image], labels: list[str], height: int) -> Image.Image:
    tiles = []
    for image in images:
        scale = height / image.height
        tiles.append(_flat(image).resize((max(1, int(image.width * scale)), height), Image.Resampling.LANCZOS))
    gap, band = 12, 30
    canvas = Image.new("RGB", (sum(t.width for t in tiles) + gap * (len(tiles) + 1), height + band + gap * 2),
                       (24, 24, 28))
    draw = ImageDraw.Draw(canvas)
    x = gap
    for tile, label in zip(tiles, labels):
        canvas.paste(tile, (x, gap))
        draw.text((x + 4, gap + height + 6), label[: max(6, tile.width // 9)], fill=(235, 225, 210), font=_font(18))
        x += tile.width + gap
    return canvas


def _sheet(images: list[Image.Image], labels: list[str], cell: int = 360) -> Image.Image:
    columns = 4 if len(images) > 6 else 3 if len(images) > 2 else len(images)
    rows = (len(images) + columns - 1) // columns
    band, gap = 28, 10
    canvas = Image.new("RGB", (columns * (cell + gap) + gap, rows * (cell + band + gap) + gap), (24, 24, 28))
    draw = ImageDraw.Draw(canvas)
    for i, (image, label) in enumerate(zip(images, labels)):
        tile = _flat(image)
        tile.thumbnail((cell, cell), Image.Resampling.LANCZOS)
        x = gap + (i % columns) * (cell + gap)
        y = gap + (i // columns) * (cell + band + gap)
        canvas.paste(tile, (x + (cell - tile.width) // 2, y + (cell - tile.height) // 2))
        draw.text((x + 4, y + cell + 4), label[:38], fill=(235, 225, 210), font=_font(16))
    return canvas


def _when(row: dict[str, Any]) -> str:
    stamp = row.get("said_at") or row.get("mtime") or 0
    if not stamp:
        return ""
    return datetime.fromtimestamp(stamp, timezone.utc).astimezone(ZoneInfo(TIMEZONE)).strftime("%a %d %b %Y %I:%M %p")


def _describe(row: dict[str, Any], number: int | None = None) -> str:
    bits = [f"{number}) " if number else "", row.get("path", "")]
    extra = []
    if row.get("who"):
        to = row.get("chat_with") if row.get("who") == "Owner" else ""
        extra.append(f"from {row['who']}" + (f", in {to}'s chat" if to else ""))
    if _when(row):
        extra.append(_when(row))
    if row.get("message_id"):
        extra.append(f"message_id {row['message_id']}")
    if extra:
        bits.append("  [" + "; ".join(extra) + "]")
    if row.get("caption"):
        bits.append(f"\n     said with it: {row['caption']}")
    return "".join(bits)


def look(what: str = "", crop: str = "", at_size: int = 0, compare: str = "", sheet: int = 0,
         pick: int = 1, identity: str = "", max_dimension: int = 1536) -> tuple[str, bytes, str]:
    """Find and prepare a picture. Returns (text for the companion, encoded preview bytes, mime type)."""
    from services.anam_media import _prepare

    if not 128 <= int(max_dimension) <= 2048:
        raise ValueError("max_dimension must be between 128 and 2048.")
    lines: list[str] = []
    if sheet:
        count = max(2, min(int(sheet), MAX_SHOWN))
        shown, others = _resolve(what, identity)
        rows = (shown + others)[:count]
        images, labels = [], []
        for i, row in enumerate(rows, 1):
            data, row = _read(row)
            images.append(_open(data))
            labels.append(f"{i}) {row.get('name', '')}")
            lines.append(_describe(row, i))
        composed = _sheet(images, labels)
        lines.insert(0, f"Contact sheet of the {len(rows)} newest matches, numbered. "
                        "Look at one full size with pick=<number> (same words, no sheet).")
    else:
        shown, others = _resolve(what, identity)
        candidates = shown + others
        index = max(1, int(pick or 1)) - 1
        if index >= len(candidates):
            raise ValueError(f"pick={pick}, but only {len(candidates)} pictures matched.")
        row = candidates[index]
        data, row = _read(row)
        image = _open(data)
        original = image.size
        if crop:
            image = image.crop(_crop_box(crop, *image.size))
        first_label = row.get("name", "this")
        images, labels = [image], [first_label]
        described = [_describe(row)]
        for ref in [r.strip() for r in (compare or "").split("|") if r.strip()][:3]:
            other_shown, _ = _resolve(ref, identity)
            other_data, other_row = _read(other_shown[0])
            other = _open(other_data)
            if crop:
                other = other.crop(_crop_box(crop, *other.size))
            images.append(other)
            labels.append(other_row.get("name", ref))
            described.append(_describe(other_row))
        if len(images) > 1:
            composed = _labelled_row(images, labels, min(900, max(i.height for i in images)))
            lines.append(f"Side by side, left to right ({len(images)}):")
            lines += [f"{i}) " + d for i, d in enumerate(described, 1)]
        else:
            composed = _flat(image)
            lines.append(described[0])
        lines.append(f"Original size {original[0]}x{original[1]}" + (f"; cropped to {crop}" if crop else "") + ".")
        if at_size:
            size = max(48, min(int(at_size), 1024))
            composed.thumbnail((size, size), Image.Resampling.LANCZOS)
            lines.append(f"Shown at {composed.width}x{composed.height}, the size it would really be seen at "
                         "(not enlarged).")
        rest = [r for i, r in enumerate(candidates) if i != index][:8]
        if rest and not compare:
            lines.append("Other matches, newest first (use pick=<n> to see one):")
            numbered = [(i + 1, r) for i, r in enumerate(candidates) if i != index][:8]
            lines += [_describe(r, n) for n, r in numbered]
    out = BytesIO()
    composed.save(out, format="PNG")
    record = _prepare(out.getvalue(), None, int(max_dimension) if not at_size else max(128, composed.width,
                      composed.height), "look:" + (what or "")[:200],
                      hashlib.sha256(out.getvalue()).hexdigest())
    from services.anam_media import attachment_path
    preview = attachment_path(record["media_id"]).read_bytes()
    lines.append(f"media_id {record['media_id']} (reusable for 24 hours with anam_view_image).")
    return "\n".join(lines), preview, record["mimeType"]
