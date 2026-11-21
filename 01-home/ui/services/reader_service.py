"""The Reader: a read-aloud page (like ElevenReader) on a local voice.

# ANAM GUIDE: THE READER (services/reader_service.py)
# What: Give it a web link, a PDF, a text/markdown/html file, or pasted
#       words. It pulls out the readable words, cuts them into short pieces,
#       and reads each piece aloud in a companion's LOCAL cloned voice through
#       VoiceStudio (Docker container `omnivoice`, 127.0.0.1:3900). If you
#       point ANAM_VOICE_FLIP_CHECK at a checker script (it gets the wav path and
#       exits 0 when the voice is clean, non-zero when it jumps an octave
#       mid-word), every piece goes through it and is re-made on a new seed if it
#       breaks. With no checker set, every rendered piece is kept as it is.
#       Listening can start as soon as the first piece is ready.
# Why:  a private read-aloud for web pages, PDFs and uploaded files, on your own
#       voices, with no outside content rules. Nothing here leaves the machine
#       except the page fetch.
# Store: data/reader/<item_id>/meta.json (+ text.txt, chunks/NNN.mp3).
#        Plain JSON and mp3, readable with a text editor in fifty years.
# Voices: data/reader/voices/<name>.wav + <name>.txt (the clip's own words;
#         VoiceStudio refuses a clone without them). A companion's voice goes in
#         only by their own choice.
# Worker: one background thread renders one piece at a time (one GPU). It is
#         started by any reader route, and picks up unfinished items after a
#         restart, so nothing is lost when the server stops mid-reading.
# Safety: the link fetcher refuses anything that resolves to this machine or
#         the home network (so a page can't make Anam reach 127.0.0.1:3900 or
#         Home Assistant). The VoiceStudio key is read server-side and never
#         reaches the page.
# Called by: api/reader.py (the /reader page, static/reader.html).
# Tests: tests/test_reader_service.py.
"""
from __future__ import annotations

import ipaddress
import json
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import wave
from pathlib import Path
from urllib.parse import urlparse

import os

import config

VOICESTUDIO = "http://127.0.0.1:3900"
VOICESTUDIO_ENV = Path.home() / ".voicestudio" / "omnivoice.env"
# Optional octave-flip checker script; empty means no check.
FLIP_CHECK = os.getenv("ANAM_VOICE_FLIP_CHECK", "").strip()
SEEDS = (42, 7, 19, 101, 257, 1009)
CHUNK_LIMIT = 260
MAX_FETCH_BYTES = 8 * 1024 * 1024
MAX_TEXT_CHARS = 400_000
DEFAULT_VOICE = "claude"
DEFAULT_SPEED = 0.95

_lock = threading.RLock()
_worker: threading.Thread | None = None
_wake = threading.Event()


class ReaderError(Exception):
    """A plain-words problem to show the reader (bad link, empty page, unknown item)."""


# --------------------------------------------------------------------------- paths

def root() -> Path:
    path = Path(config.DATA_DIR) / "reader"
    path.mkdir(parents=True, exist_ok=True)
    return path


def voices_dir() -> Path:
    path = root() / "voices"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _item_dir(item_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{12}", item_id or ""):
        raise ReaderError("no such reading")
    return root() / item_id


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def load(item_id: str) -> dict:
    meta = _item_dir(item_id) / "meta.json"
    if not meta.exists():
        raise ReaderError("no such reading")
    return json.loads(meta.read_text(encoding="utf-8"))


def _save(item: dict) -> None:
    d = _item_dir(item["id"])
    if d.exists():
        _write_json(d / "meta.json", item)


# --------------------------------------------------------------------------- text

_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def clean_text(text: str) -> str:
    """Make written text speakable: drop markdown marks, keep the words."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _MD_LINK.sub(r"\1", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.M)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*>\s?", "", text, flags=re.M)
    text = re.sub(r"(\*\*|__|\*|_|`)", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def chunk_text(text: str, limit: int = CHUNK_LIMIT) -> list[str]:
    """Pieces of about one or two sentences, never splitting a sentence if it fits.

    Paragraph breaks always end a piece, so the reading pauses where the page does.
    A sentence longer than the limit is split at commas, then at spaces.
    """
    pieces: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = re.sub(r"\s+", " ", para).strip()
        if not para:
            continue
        cur = ""
        for sentence in re.split(r"(?<=[.!?…])\s+(?=[\"'“‘(A-Z0-9])", para):
            for part in _split_long(sentence, limit):
                if cur and len(cur) + 1 + len(part) > limit:
                    pieces.append(cur)
                    cur = part
                else:
                    cur = f"{cur} {part}".strip()
        if cur:
            pieces.append(cur)
    return [p for p in pieces if re.search(r"\w", p)]


def _split_long(sentence: str, limit: int) -> list[str]:
    if len(sentence) <= limit:
        return [sentence]
    out, cur = [], ""
    for bit in re.split(r"(?<=[,;:])\s+|\s+", sentence):
        if cur and len(cur) + 1 + len(bit) > limit:
            out.append(cur)
            cur = bit
        else:
            cur = f"{cur} {bit}".strip()
    if cur:
        out.append(cur)
    return out


def html_to_text(html: str) -> tuple[str, str]:
    """(title, readable words) from a web page: the article, not the menus."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    title = ""
    og = soup.find("meta", attrs={"property": "og:title"})
    if og and og.get("content"):
        title = og["content"].strip()
    elif soup.title and soup.title.string:
        title = soup.title.string.strip()
    for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "aside",
                     "form", "button", "svg", "iframe", "figure"]):
        tag.decompose()
    body = soup.find("article") or soup.find("main") or soup.body or soup
    blocks = []
    for el in body.find_all(["h1", "h2", "h3", "h4", "p", "li", "blockquote", "pre"]):
        if el.find_parent(["li", "blockquote"]) and el.name in ("p",):
            continue
        words = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
        if len(words) >= 2:
            blocks.append(words)
    if not blocks:
        blocks = [re.sub(r"\s+", " ", body.get_text(" ", strip=True))]
    return title, "\n\n".join(blocks)


def pdf_to_text(data: bytes) -> str:
    import fitz  # PyMuPDF

    with fitz.open(stream=data, filetype="pdf") as doc:
        pages = [page.get_text("text") for page in doc]
    text = "\n\n".join(pages)
    # A PDF breaks lines mid-sentence; join them back unless a blank line says paragraph.
    text = re.sub(r"(?<![.!?:\n])\n(?!\n)", " ", text)
    return text


# --------------------------------------------------------------------------- the link fetch

# How the link fetch stays safe:
#  - an ALLOW-list: an address must be ip.is_global (a deny-list of flags lets addresses
#    like 100.100.1.1, Tailscale's CGNAT range, through), and ::ffff: mapped forms are unwrapped;
#  - the name is resolved ONCE and the connection goes to that checked address (Host header
#    and TLS SNI/hostname check keep the real name), so a DNS answer can't change between
#    the check and the connect; then the socket's peer is checked again before any body is read;
#  - the scheme is checked again on every redirect hop, refused in plain words;
#  - one deadline for the whole fetch, so a server that drips a byte at a time can't hold
#    the thread (the per-read timeout alone never ends). The body is read with read1, not
#    stream(): in testing, stream(65536) on a Content-Length drip never let the deadline
#    check run (still hanging at 25 s with a 3 s deadline).
FETCH_DEADLINE_S = 60
_REDIRECTS = (301, 302, 303, 307, 308)
_INSIDE = "That link points inside the house, so I won't open it."
_USER_AGENT = "Mozilla/5.0 (AnamReader; personal)"


def _address_is_public(addr: str) -> bool:
    ip = ipaddress.ip_address(str(addr).split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


def _resolve_public(host: str, port: int) -> str:
    """The one address to connect to. Every address the name gives must be public."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise ReaderError("I couldn't find that website.") from exc
    addrs = [info[4][0] for info in infos]
    if not addrs:
        raise ReaderError("I couldn't find that website.")
    if not all(_address_is_public(a) for a in addrs):
        raise ReaderError(_INSIDE)
    return addrs[0]


def _check_peer(resp) -> None:
    """Where the socket really went, checked before a byte of the body is read."""
    conn = getattr(resp, "connection", None) or getattr(resp, "_connection", None)
    sock = getattr(conn, "sock", None)
    if sock is None:
        raise ReaderError("I couldn't check where that link really went, so I stopped.")
    if not _address_is_public(sock.getpeername()[0]):
        raise ReaderError(_INSIDE)


def _open_pinned(url: str, deadline: float):
    """(response, pool) for one GET with no redirects, connected to the checked address."""
    import certifi
    import urllib3

    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ReaderError("That doesn't look like a web link.")
    host = p.hostname
    try:
        port = p.port or (443 if p.scheme == "https" else 80)
    except ValueError as exc:
        raise ReaderError("That doesn't look like a web link.") from exc
    addr = _resolve_public(host, port)
    left = deadline - time.monotonic()
    if left <= 0:
        raise ReaderError("That page took too long to arrive, so I stopped.")
    timeout = urllib3.Timeout(connect=min(10.0, left), read=min(25.0, left))
    kw = dict(host=addr, port=port, timeout=timeout, retries=False, maxsize=1)
    if p.scheme == "https":
        pool = urllib3.HTTPSConnectionPool(server_hostname=host, assert_hostname=host,
                                           cert_reqs="CERT_REQUIRED", ca_certs=certifi.where(), **kw)
    else:
        pool = urllib3.HTTPConnectionPool(**kw)
    path = (p.path or "/") + (f"?{p.query}" if p.query else "")
    host_header = f"[{host}]" if ":" in host else host
    if p.port:
        host_header += f":{p.port}"
    try:
        resp = pool.urlopen("GET", path, redirect=False, retries=False, preload_content=False,
                            assert_same_host=False,
                            headers={"Host": host_header, "User-Agent": _USER_AGENT,
                                     "Accept-Encoding": "gzip, deflate"})
        _check_peer(resp)
    except urllib3.exceptions.HTTPError as exc:
        pool.close()
        raise ReaderError(f"I couldn't reach that website ({exc.__class__.__name__}).") from exc
    except BaseException:
        pool.close()
        raise
    return resp, pool


def _read_body(resp, deadline: float) -> bytes:
    # read1, never stream(): stream(n) waits inside one block until n bytes arrive, so a page
    # with a Content-Length dripping a byte at a time never let the deadline check run
    # (seen with a test server that drips bytes). read1 hands back as soon as ANY bytes come,
    # and only returns empty when the body is done.
    import urllib3

    body = b""
    try:
        while True:
            block = resp.read1(65536, decode_content=True)
            if not block:
                return body
            body += block
            if len(body) > MAX_FETCH_BYTES:
                raise ReaderError("That page is too big for me to read.")
            if time.monotonic() > deadline:
                raise ReaderError("That page took too long to arrive, so I stopped.")
    except urllib3.exceptions.HTTPError as exc:
        raise ReaderError(f"That page stopped arriving ({exc.__class__.__name__}).") from exc


def fetch_url(url: str) -> tuple[str, str]:
    """(title, words) for a public web page. Refuses this machine and the home network."""
    from urllib.parse import urljoin

    current = (url or "").strip()
    deadline = time.monotonic() + FETCH_DEADLINE_S
    for _hop in range(6):
        resp, pool = _open_pinned(current, deadline)
        if resp.status in _REDIRECTS:
            nxt = urljoin(current, resp.headers.get("location", ""))
            resp.release_conn()
            pool.close()
            if urlparse(nxt).scheme not in ("http", "https"):
                raise ReaderError("That link tried to send me somewhere that isn't a web page, "
                                  "so I stopped.")
            current = nxt
            continue
        break
    else:
        raise ReaderError("That link kept redirecting.")
    try:
        if resp.status >= 400:
            raise ReaderError(f"The website said no ({resp.status}).")
        body = _read_body(resp, deadline)
        ctype = (resp.headers.get("content-type") or "").lower()
    finally:
        resp.release_conn()
        pool.close()
    if "pdf" in ctype or current.lower().endswith(".pdf"):
        return Path(urlparse(current).path).name or "PDF", pdf_to_text(body)
    m = re.search(r"charset=[\"']?([\w.:-]+)", ctype)
    try:
        html = body.decode(m.group(1) if m else "utf-8", errors="replace")
    except LookupError:
        html = body.decode("utf-8", errors="replace")
    return html_to_text(html)


# --------------------------------------------------------------------------- items

def create(title: str, text: str, source: str, kind: str,
           voice: str = DEFAULT_VOICE, speed: float = DEFAULT_SPEED) -> dict:
    words = clean_text(text)[:MAX_TEXT_CHARS]
    pieces = chunk_text(words)
    if not pieces:
        raise ReaderError("I couldn't find any words to read there.")
    if not (voices_dir() / f"{voice}.wav").exists():
        raise ReaderError(f"There's no local voice called {voice} yet.")
    item_id = uuid.uuid4().hex[:12]
    d = root() / item_id
    (d / "chunks").mkdir(parents=True)
    (d / "text.txt").write_text(words, encoding="utf-8")
    item = {
        "id": item_id,
        "title": (title or "").strip()[:200] or pieces[0][:60],
        "source": source,
        "kind": kind,
        "voice": voice,
        "speed": max(0.6, min(1.3, float(speed))),
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "status": "queued",
        "error": "",
        "position": {"chunk": 0, "t": 0.0},
        "chunks": [{"text": p, "file": None, "seconds": None, "seed": None, "flips": 0}
                   for p in pieces],
    }
    with _lock:
        _save(item)
    ensure_worker()
    return item


def summary(item: dict) -> dict:
    done = sum(1 for c in item["chunks"] if c["file"])
    seconds = sum(c["seconds"] or 0 for c in item["chunks"])
    return {k: item[k] for k in ("id", "title", "source", "kind", "voice", "created",
                                 "status", "error", "position")} | {
        "pieces": len(item["chunks"]), "ready": done, "seconds": round(seconds, 1)}


def list_items() -> list[dict]:
    out = []
    for meta in root().glob("*/meta.json"):
        try:
            out.append(summary(json.loads(meta.read_text(encoding="utf-8"))))
        except (OSError, ValueError, KeyError):
            continue
    return sorted(out, key=lambda s: s["created"], reverse=True)


def set_position(item_id: str, chunk: int, t: float) -> dict:
    with _lock:
        item = load(item_id)
        chunk = max(0, min(int(chunk), len(item["chunks"]) - 1))
        item["position"] = {"chunk": chunk, "t": max(0.0, float(t))}
        _save(item)
    return item["position"]


def delete(item_id: str) -> None:
    with _lock:
        d = _item_dir(item_id)
        if not d.exists():
            raise ReaderError("no such reading")
        shutil.rmtree(d)


def chunk_path(item_id: str, n: int) -> Path:
    item = load(item_id)
    if not 0 <= n < len(item["chunks"]) or not item["chunks"][n]["file"]:
        raise ReaderError("that piece isn't ready yet")
    return _item_dir(item_id) / "chunks" / item["chunks"][n]["file"]


# --------------------------------------------------------------------------- the voice

def _key() -> str:
    for line in VOICESTUDIO_ENV.read_text(encoding="utf-8").splitlines():
        if line.startswith("OMNIVOICE_API_KEY="):
            return line.split("=", 1)[1].strip()
    raise ReaderError("VoiceStudio key not found")


def render_piece(text: str, voice: str, seed: int, speed: float, out_wav: Path) -> None:
    """One piece through VoiceStudio. Replaced in tests."""
    import requests

    ref = voices_dir() / f"{voice}.wav"
    ref_text = (voices_dir() / f"{voice}.txt").read_text(encoding="utf-8").strip()
    with open(ref, "rb") as fh:
        r = requests.post(
            VOICESTUDIO + "/generate",
            headers={"Authorization": "Bearer " + _key()},
            data={"text": text, "language": "English", "seed": str(seed),
                  "speed": str(speed), "ref_text": ref_text},
            files={"ref_audio": (ref.name, fh, "audio/wav")},
            timeout=900,
        )
    r.raise_for_status()
    out_wav.write_bytes(r.content)


def voice_is_clean(wav: Path) -> bool:
    """True when no octave flip, or when no checker is set up. Replaced in tests."""
    if not FLIP_CHECK or not Path(FLIP_CHECK).is_file():
        return True
    res = subprocess.run([sys.executable, FLIP_CHECK, str(wav)],
                         capture_output=True, text=True, timeout=300)
    return res.returncode == 0


def to_mp3(wav: Path, mp3: Path) -> float:
    with wave.open(str(wav)) as w:
        seconds = w.getnframes() / float(w.getframerate())
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-b:a", "128k", str(mp3)],
                   check=True, timeout=300)
    return seconds


def _next_job() -> tuple[dict, int] | None:
    candidates = []
    for meta in root().glob("*/meta.json"):
        try:
            item = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if item.get("status") in ("queued", "rendering"):
            candidates.append(item)
    for item in sorted(candidates, key=lambda i: i["created"]):
        for n, c in enumerate(item["chunks"]):
            if not c["file"]:
                return item, n
        item["status"] = "ready"
        with _lock:
            _save(item)
    return None


def work_one() -> bool:
    """Render the next missing piece of the oldest unfinished reading. False when idle."""
    job = _next_job()
    if not job:
        return False
    item, n = job
    d = _item_dir(item["id"])
    piece = item["chunks"][n]
    clean_wav, flips, used_seed = None, 0, None
    try:
        for seed in SEEDS:
            wav = d / "chunks" / f"{n:04d}_s{seed}.wav"
            render_piece(piece["text"], item["voice"], seed, item["speed"], wav)
            if voice_is_clean(wav):
                clean_wav, used_seed = wav, seed
                break
            flips += 1
            wav.unlink(missing_ok=True)
        if clean_wav is None:
            # Every seed broke. Stop and say so plainly (a "try again" button on the
            # page re-queues it) rather than play a voice that flips.
            raise ReaderError(f"the voice broke on every try ({len(SEEDS)} seeds)")
        mp3_name = f"{n:04d}.mp3"
        seconds = to_mp3(clean_wav, d / "chunks" / mp3_name)
        clean_wav.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001 - a broken piece must never kill the worker
        with _lock:
            try:
                fresh = load(item["id"])
            except ReaderError:
                return True
            fresh["status"] = "failed"
            fresh["error"] = f"Piece {n + 1}: {exc}"[:300]
            _save(fresh)
        return True
    with _lock:
        try:
            fresh = load(item["id"])
        except ReaderError:
            return True  # deleted mid-piece
        fresh["chunks"][n].update(file=mp3_name, seconds=round(seconds, 2),
                                  seed=used_seed, flips=flips)
        fresh["status"] = ("ready" if all(c["file"] for c in fresh["chunks"])
                           else "rendering")
        _save(fresh)
    return True


def retry(item_id: str) -> dict:
    with _lock:
        item = load(item_id)
        item["status"], item["error"] = "queued", ""
        _save(item)
    ensure_worker()
    return item


def _run() -> None:
    while True:
        try:
            busy = work_one()
        except Exception:  # noqa: BLE001 - keep the reader alive
            busy = False
        if not busy:
            _wake.wait(timeout=30)
            _wake.clear()


def ensure_worker() -> None:
    global _worker
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_run, name="anam-reader", daemon=True)
            _worker.start()
    _wake.set()
