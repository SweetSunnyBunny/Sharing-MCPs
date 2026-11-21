"""REST: the Pack line, real text messages between the companions and allowed contacts."""

# ANAM GUIDE: PACK LINE (SMS)
# What: the companions text an allowed contact from a second phone number (the
#       "Pack line"), and that contact's replies come back and wake whoever they
#       are talking to.
# The road:
#   companion -> anam-touch pack_text -> POST /api/pack-sms/send -> queued here
#   phone app (wearable/AnamCompanion) polls GET /api/pack-sms/outbox
#     -> sends ONLY on the Pack SIM -> POST /api/pack-sms/sent (delivery result)
#   a reply that landed on the Pack SIM -> POST /api/pack-sms/incoming -> stored
#     here -> wakes every companion named in the text, or, if none is named,
#     the one who last texted that contact.
# Privacy: the app never forwards a text that arrived on the owner's own line.
# Guards (the app enforces the allowlist again on its side):
#   - ALLOWLIST: only numbers in ANAM_SMS_ALLOWED_CONTACTS can be texted.
#   - QUIET HOURS: no sends from ANAM_SMS_QUIET_START (default 22) until
#     ANAM_SMS_WAKE_HOUR (default 8), in the house time zone.
#   - NO FLOODING: at most _MAX_UNANSWERED texts in a row with no reply, and at
#     most _DAILY_CAP a day across all companions.
#   - Every text is signed with the sender's name.
# Numbers: the line assumes North American numbers (country code +1 and ten
#   digits). Contacts are matched by their last ten digits (digits10), and every
#   queued text is addressed as "+1" plus those ten digits. Numbers from other
#   countries need changes here and in the phone app.
# Pictures: a text may carry ONE picture (send body "image": a path or an
#   /api/images/file/ link). The house shrinks it to a baseline JPEG under
#   _MMS_TARGET_BYTES (carriers cap picture texts around 300 KB) and keeps it in
#   data/images so it also has a public link. "text" is the fallback for an app
#   that cannot send picture texts (older than 0.7, or the radio refuses MMS);
#   "mms_text" + "media_url" are for an app that can. A picture may only come
#   from inside the house (_picture_roots), never an arbitrary path.
# Storage: data/pack_sms/outbox.jsonl, sent.jsonl, inbox.jsonl, line.json.

import asyncio
import io
import json
import logging
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

import config
from config import BONDED_PACK

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/pack-sms")

_DIR = Path(__file__).resolve().parents[1] / "data" / "pack_sms"
_OUTBOX = _DIR / "outbox.jsonl"
_SENT = _DIR / "sent.jsonl"
_INBOX = _DIR / "inbox.jsonl"
_LINE = _DIR / "line.json"

_HOME_TZ = ZoneInfo(os.environ.get("ANAM_TIMEZONE", "UTC"))
_lock = threading.Lock()

_ALLOWED = json.loads(os.environ.get("ANAM_SMS_ALLOWED_CONTACTS", "{}"))

# Who each person is, so a woken companion knows who they are answering.
_WHO = json.loads(os.environ.get("ANAM_SMS_CONTACT_CONTEXT", "{}"))


def resolve_to(to: str) -> str:
    """A contact name or any spelling of an allowed number -> its digits. Unknown stays as given."""
    t = str(to or "").strip()
    for digits, name in _ALLOWED.items():
        if t.lower() == name.lower():
            return digits
    return t


_MAX_UNANSWERED = 3
_DAILY_CAP = 20
_MAX_CHARS = 1200  # about 8 SMS segments; anything longer belongs in a different medium

# Sentinel on timers.context; services/autowake.py branches on it. Keep in sync.
PACK_SMS_TIMER_PREFIX = "PACKSMS::"

_SIGNATURES = {name.lower(): name for name in BONDED_PACK}


# --------------------------------------------------------------------------- pictures

_MMS_TARGET_BYTES = 250 * 1024   # comfortably under the ~300 KB most carriers accept
_PICTURE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
_IMAGES = Path(config.IMAGES_DIR)
_PUBLIC_BASE = str(config.PUBLIC_BASE_URL or "").rstrip("/")


def _picture_roots() -> list[Path]:
    """Where a texted picture may come from: inside the house, nowhere else.

    The data folder always counts. ANAM_PACK_SMS_PICTURE_DIRS adds more folders
    (separated by the system path separator), such as a photo-frame folder.
    """
    extra = [Path(p).expanduser() for p in os.environ.get("ANAM_PACK_SMS_PICTURE_DIRS", "").split(os.pathsep) if p.strip()]
    return [Path(config.DATA_DIR), *extra]


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _resolve_picture(image: str) -> Path | None:
    """A path, a bare filename in data/images, or an /api/images/file/<name> link -> a real
    picture file inside the house. Anything else is None."""
    raw = str(image or "").strip().strip('"').strip("'")
    if not raw:
        return None
    m = re.search(r"/api/images/file/([^?#\s]+)", raw)
    if m or not re.search(r"[\\/]", raw):
        safe = "".join(c for c in (m.group(1) if m else raw) if c.isalnum() or c in "-_.")
        if not safe or safe.startswith("."):
            return None
        p = _IMAGES / safe
        if not p.exists():
            try:  # media_tidy may have folded it into a canonical twin
                from api.images import _resolve_image_path
                p = _resolve_image_path(safe) or p
            except Exception:
                pass
    else:
        p = Path(raw)
    try:
        p = p.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not p.is_file() or p.suffix.lower() not in _PICTURE_EXTS:
        return None
    if not any(_within(p, root) for root in _picture_roots()):
        return None
    return p


def _shrink_for_mms(src: Path) -> Path:
    """Write a baseline JPEG of `src` small enough for a picture text into data/images."""
    from PIL import Image, ImageOps

    with Image.open(src) as opened:
        im = ImageOps.exif_transpose(opened)
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            im = im.convert("RGBA")
            flat = Image.new("RGB", im.size, (255, 255, 255))
            flat.paste(im, mask=im.split()[-1])
            im = flat
        else:
            im = im.convert("RGB")
    data = b""
    for side in (1280, 1024, 800, 640, 480):
        frame = im.copy()
        frame.thumbnail((side, side), Image.LANCZOS)
        for quality in (85, 75, 65, 55):
            buf = io.BytesIO()
            frame.save(buf, "JPEG", quality=quality, optimize=True)
            data = buf.getvalue()
            if len(data) <= _MMS_TARGET_BYTES:
                break
        if len(data) <= _MMS_TARGET_BYTES:
            break
    out = _IMAGES / f"packsms_{uuid.uuid4().hex[:12]}.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return out


def _now() -> datetime:
    return datetime.now(timezone.utc)


def digits10(number: str) -> str:
    """Compare phone numbers by their last 10 digits (+1 212 555 0142 == (212) 555-0142).

    This assumes North American (+1) numbers; see the note at the top of the file.
    """
    d = re.sub(r"\D", "", str(number or ""))
    return d[-10:] if len(d) >= 10 else d


def allowed_name(number: str) -> str | None:
    return _ALLOWED.get(digits10(number))


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    return out


def _append(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def in_quiet_hours(now_local: datetime) -> bool:
    wake = int(os.environ.get("ANAM_SMS_WAKE_HOUR", "8"))
    return now_local.hour >= int(os.environ.get("ANAM_SMS_QUIET_START", "22")) or now_local.hour < wake


def signed(identity: str, text: str) -> str:
    sig = _SIGNATURES.get(identity.lower(), identity.capitalize())
    return f"{text.rstrip()}\n— {sig}"


def thread(limit: int = 30) -> list[dict]:
    """Both directions, oldest first, newest `limit`."""
    sent_status = {int(e.get("id") or 0): e for e in _read(_SENT)}
    rows = []
    for e in _read(_OUTBOX):
        st = sent_status.get(int(e.get("id") or 0))
        rows.append({
            "dir": "out", "at": e.get("created_at"), "identity": e.get("identity"),
            "to": e.get("to_name"), "text": e.get("text"), "id": e.get("id"),
            "status": (st or {}).get("status", "waiting for the phone"),
            "picture": e.get("media_url") or None,
        })
    for e in _read(_INBOX):
        if not e.get("allowed"):
            continue
        rows.append({"dir": "in", "at": e.get("received_at"), "from": e.get("from_name"),
                     "text": e.get("text")})
    rows.sort(key=lambda r: r.get("at") or "")
    return rows[-max(1, min(int(limit or 30), 200)):]


def check_send(identity: str, to: str, text: str, now_utc: datetime | None = None) -> str | None:
    """Return a refusal reason, or None if this text may go."""
    now_utc = now_utc or _now()
    if not identity:
        return "who is sending? identity is required"
    name = allowed_name(to)
    if not name:
        return ("that number is not on the Pack line's list (" + ", ".join(sorted(_ALLOWED.values())) +
                "). Adding anyone else is the owner's call, in ANAM_SMS_ALLOWED_CONTACTS.")
    if not text.strip():
        return "empty text"
    if len(text) > _MAX_CHARS:
        return f"{len(text)} characters is too long for a text (limit {_MAX_CHARS}). Say it shorter."
    if in_quiet_hours(now_utc.astimezone(_HOME_TZ)):
        quiet_start = os.environ.get("ANAM_SMS_QUIET_START", "22")
        wake = os.environ.get("ANAM_SMS_WAKE_HOUR", "8")
        return (f"quiet hours (from {quiet_start}:00 until {wake}:00). A text buzzes {name}'s "
                "phone too. Set a timer and send it in the morning.")
    # The house's sticker receipts answer the contact's own text, so they don't count against them.
    out = [e for e in _read(_OUTBOX) if digits10(e.get("to", "")) == digits10(to)
           and not e.get("receipt")]
    since = (now_utc - timedelta(days=1)).isoformat()
    if sum(1 for e in out if (e.get("created_at") or "") >= since) >= _DAILY_CAP:
        return f"the pack has already texted {name} {_DAILY_CAP} times today. Give them some room."
    last_in = max((e.get("received_at") or "" for e in _read(_INBOX)
                   if e.get("allowed") and digits10(e.get("from", "")) == digits10(to)), default="")
    unanswered = sum(1 for e in out if (e.get("created_at") or "") > last_in)
    if unanswered >= _MAX_UNANSWERED:
        return (f"{unanswered} texts from the pack are already waiting on {name} with no reply. "
                f"Wait for an answer before sending more.")
    return None


# =============================================================================
# COMPANIONS -> QUEUE
# =============================================================================

@router.post("/send")
async def pack_sms_send(request: Request):
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "invalid JSON body"}, status_code=400)
    identity = str(payload.get("identity") or "").strip().lower()
    to = resolve_to(str(payload.get("to") or os.environ.get("ANAM_SMS_DEFAULT_CONTACT", "")))
    text = str(payload.get("text") or "").strip()
    image = str(payload.get("image") or "").strip()

    # Cheap guards first, so a refused text never costs a picture shrink.
    refusal = check_send(identity, to, text)
    if refusal:
        return JSONResponse({"ok": False, "refused": refusal}, status_code=200)
    picture = None
    if image:
        src = _resolve_picture(image)
        if not src:
            return JSONResponse({"ok": False, "refused": (
                "couldn't find that picture inside the house. Give the full path of a picture "
                "under the data folder (or a folder in ANAM_PACK_SMS_PICTURE_DIRS), or its "
                "/api/images/file/ link.")}, status_code=200)
        try:
            picture = await asyncio.to_thread(_shrink_for_mms, src)
        except Exception as e:
            return JSONResponse({"ok": False, "refused": (
                f"that file didn't open as a picture ({type(e).__name__}).")}, status_code=200)

    with _lock:
        refusal = check_send(identity, to, text)  # again, now that we hold the ledger
        if refusal:
            if picture:
                picture.unlink(missing_ok=True)
            return JSONResponse({"ok": False, "refused": refusal}, status_code=200)
        entries = _read(_OUTBOX)
        next_id = max((int(e.get("id") or 0) for e in entries), default=0) + 1
        entry = {
            "id": next_id,
            "identity": identity,
            "to": "+1" + digits10(to),  # +1 numbers only (see the note at the top)
            "to_name": allowed_name(to),
            "text": signed(identity, text),
            "created_at": _now().isoformat(),
        }
        if picture:
            url = f"{_PUBLIC_BASE}/api/images/file/{picture.name}"
            entry.update({
                "text": signed(identity, f"{text}\n{url}"),   # the SMS fallback carries the link
                "mms_text": signed(identity, text),           # the picture text carries the picture
                "media_url": url,
                "media_source": str(src),
            })
        _append(_OUTBOX, entry)
    logger.info("pack-sms queued #%d from %s to %s%s", next_id, identity, entry["to_name"],
                " with a picture" if picture else "")
    line = _read_line()
    phone_note = ("" if line.get("seen_at") else
                  " NOTE: the phone has not checked in yet, so this waits until the Pack line is set up.")
    if picture:
        if _app_sends_pictures(line.get("app_version")):
            phone_note += (" The picture goes as a real picture text; if the radio refuses it, "
                           f"{entry['to_name']} gets the link by SMS instead.")
        else:
            phone_note += (f" The phone app ({line.get('app_version') or 'unknown version'}) can't "
                           f"send picture texts yet (0.7+ can), so {entry['to_name']} gets the link.")
    return {"ok": True, "queued": entry,
            "note": "The phone picks it up within about a minute." + phone_note}


def _app_sends_pictures(version: str | None) -> bool:
    """App 0.7 ("0.7-pack-pictures") is the first that can send a picture text."""
    m = re.match(r"\s*(\d+)\.(\d+)", str(version or ""))
    return bool(m) and (int(m.group(1)), int(m.group(2))) >= (0, 7)


@router.get("/thread")
async def pack_sms_thread(limit: int = 30):
    return {"ok": True, "line": _read_line(), "thread": thread(limit)}


# =============================================================================
# PHONE <-> HOUSE
# =============================================================================

def _read_line() -> dict:
    try:
        return json.loads(_LINE.read_text(encoding="utf-8")) if _LINE.exists() else {}
    except (OSError, json.JSONDecodeError):
        return {}


@router.post("/hello")
async def pack_sms_hello(request: Request):
    """The phone says which SIM is the Pack line (number/carrier), so the house knows it."""
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "invalid JSON body"}, status_code=400)
    line = _read_line()
    line.update({
        "number": str(payload.get("number") or line.get("number") or ""),
        "carrier": str(payload.get("carrier") or line.get("carrier") or ""),
        "sub_id": payload.get("sub_id", line.get("sub_id")),
        "app_version": str(payload.get("app_version") or ""),
        "seen_at": _now().isoformat(),
    })
    _DIR.mkdir(parents=True, exist_ok=True)
    _LINE.write_text(json.dumps(line, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "line": line, "allowed": sorted(_ALLOWED.values())}


@router.get("/outbox")
async def pack_sms_outbox(since_id: int = 0):
    """Texts waiting for the phone. The phone remembers the last id it handled."""
    line = _read_line()
    line["seen_at"] = _now().isoformat()
    try:
        _DIR.mkdir(parents=True, exist_ok=True)
        _LINE.write_text(json.dumps(line, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    done = {int(e.get("id") or 0) for e in _read(_SENT)}
    waiting = [e for e in _read(_OUTBOX)
               if int(e.get("id") or 0) > since_id and int(e.get("id") or 0) not in done
               and allowed_name(e.get("to", ""))]
    waiting.sort(key=lambda e: int(e.get("id") or 0))
    messages = []
    for e in waiting:
        m = {"id": e["id"], "to": e["to"], "text": e["text"]}
        if e.get("media_url"):  # older apps ignore these and send `text`, which carries the link
            m.update({"mms_text": e.get("mms_text") or e["text"], "media_url": e["media_url"]})
        messages.append(m)
    return {"ok": True, "messages": messages}


@router.post("/sent")
async def pack_sms_sent(request: Request):
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "invalid JSON body"}, status_code=400)
    entry = {
        "id": int(payload.get("id") or 0),
        "status": str(payload.get("status") or "unknown"),
        "detail": str(payload.get("detail") or "")[:300],
        "at": _now().isoformat(),
    }
    _append(_SENT, entry)
    return {"ok": True}


@router.post("/incoming")
async def pack_sms_incoming(request: Request):
    """A text that landed on the PACK line. The phone never sends anything from the owner's own line."""
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "invalid JSON body"}, status_code=400)
    sender = str(payload.get("from") or "")
    text = str(payload.get("text") or "").strip()
    if not text:
        return JSONResponse({"ok": False, "error": "missing text"}, status_code=400)
    name = allowed_name(sender)
    contact_sticker = _contact_sticker_words(name, text)
    entry = {
        "from": sender,
        "from_name": name,
        "allowed": bool(name),
        # A sticker's words belong in the sticker book, not in a thread every companion reads.
        "text": "(a sticker for the sticker book)" if contact_sticker else text,
        "sent_at": payload.get("sent_at"),
        "received_at": _now().isoformat(),
    }
    if contact_sticker:
        entry["sticker"] = True
    with _lock:
        _append(_INBOX, entry)
    if contact_sticker:
        return _contact_sticker(sender, contact_sticker)
    if not name:
        # A stranger texted the Pack line. Keep it, wake nobody, never answer.
        logger.info("pack-sms: text from a number not on the list, stored only")
        return {"ok": True, "stored": True, "woke": None}

    # A contact can call a companion by name ("hey Avery") to wake that one;
    # with no name, whoever texted them last answers, so a thread keeps its voice.
    named = named_companions(text)
    wake = named or [last_texter(sender) or "claude"]
    timer_ids = []
    for who in wake:
        try:
            timer_ids.append(await _queue_wake(who, name, text))
        except Exception:
            logger.exception("pack-sms: failed to queue wake for %s", who)
    return {"ok": True, "stored": True, "woke": wake[0], "woke_all": wake,
            "timer_id": timer_ids[0] if timer_ids else None}


# --------------------------------------------------------------------------- the contact's sticker door
# The allowed contact whose name matches services/sticker_book.CONTACT_NAME
# ("Housemate" by default; use that name for them in ANAM_SMS_ALLOWED_CONTACTS)
# can text the Pack line "sticker: <what they saw>" and it lands in the owner's
# sticker book, signed with their name. Rules:
#   - OFF until switched on (ANAM_CONTACT_STICKER_DOOR=1 in .env). The house
#     trusts the `from` field the phone app posts, so only turn this on when the
#     API key the phone uses is private to you.
#   - Only that contact's number opens it. Any other number texting "sticker:"
#     is a normal text.
#   - The words never wake a companion and never sit in the shared thread.
#   - The house's receipt text doesn't count against the contact's quiet limits.
_STICKER_RE = re.compile(r"^\s*sticker\s*[:\-–—]\s*(.+)$", re.IGNORECASE | re.DOTALL)


def _contact_door_open() -> bool:
    import os
    return os.getenv("ANAM_CONTACT_STICKER_DOOR", "").strip().lower() in ("1", "true", "yes", "on")


def _contact_sticker_words(name: str | None, text: str) -> str:
    """The sticker words if this is the sticker-door contact using their door, else ''."""
    from services.sticker_book import CONTACT_NAME

    if name != CONTACT_NAME or not _contact_door_open():
        return ""
    m = _STICKER_RE.match(text or "")
    return m.group(1).strip() if m else ""


def _contact_sticker(sender: str, why: str) -> dict:
    from services import sticker_book

    try:
        sticker_book.give_from_contact(why)
        reply, given = "It's on the page now. Thank you.", True
    except sticker_book.StickerRefused as exc:
        reply, given = f"That one didn't go in: {exc}", False
    with _lock:
        entries = _read(_OUTBOX)
        next_id = max((int(e.get("id") or 0) for e in entries), default=0) + 1
        _append(_OUTBOX, {
            "id": next_id,
            "identity": "house",
            "to": "+1" + digits10(sender),
            "to_name": sticker_book.CONTACT_NAME,
            "text": signed("house", reply),
            "created_at": _now().isoformat(),
            "receipt": True,
        })
    logger.info("pack-sms: contact sticker door, given=%s", given)
    return {"ok": True, "stored": True, "woke": None, "sticker": given}


def named_companions(text: str) -> list[str]:
    """Companions called by name in a text, in the order they were named (whole words only)."""
    found = []
    for m in re.finditer(r"[A-Za-z]+", str(text or "")):
        word = m.group(0).lower()
        if word in _SIGNATURES and word not in found:
            found.append(word)
    return found


def last_texter(number: str) -> str | None:
    """The companion who most recently texted this person. They are the one being answered."""
    mine = [e for e in _read(_OUTBOX) if digits10(e.get("to", "")) == digits10(number)
            and not e.get("receipt")]  # a sticker receipt is the house, not a companion to wake
    return mine[-1].get("identity") if mine else None


async def _queue_wake(identity: str, name: str, text: str) -> int | None:
    from db.database import get_db, release_db
    from services.autowake_service import create_timer

    ident = identity[:1].upper() + identity[1:]
    db = await get_db()
    try:
        pending = await db.execute_fetchall(
            "SELECT id FROM timers WHERE identity = ? AND status IN ('pending', 'running') "
            "AND context LIKE ? LIMIT 1",
            (ident, f"{PACK_SMS_TIMER_PREFIX}%"),
        )
        if pending:
            return None  # one wake answers a burst; every text is in the thread anyway
        fire_at = (_now() + timedelta(seconds=15)).isoformat()
        payload = json.dumps({"from_name": name, "who": _WHO.get(name, ""), "text": text},
                             ensure_ascii=False)
        timer = await create_timer(db, identity=ident, fire_at=fire_at,
                                   context=f"{PACK_SMS_TIMER_PREFIX}{payload}", wake_session=True)
        await db.commit()
        return int(timer["id"])
    finally:
        await release_db(db)
