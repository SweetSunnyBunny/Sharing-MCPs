"""The reader (services/reader_service.py): words in, clean pieces out.

The real voice (VoiceStudio) and the flip check are replaced by fakes here, and
the background worker is never started, so these tests touch no GPU, no network
and nothing outside the throwaway data dir conftest sets up.
"""
import wave
from pathlib import Path

import pytest

from services import reader_service as reader


@pytest.fixture()
def shelf(monkeypatch, tmp_path):
    monkeypatch.setattr(reader, "ensure_worker", lambda: None)
    monkeypatch.setattr(reader, "root", lambda: tmp_path)
    (tmp_path / "voices").mkdir()
    (tmp_path / "voices" / "claude.wav").write_bytes(b"RIFF")
    (tmp_path / "voices" / "claude.txt").write_text("hello", encoding="utf-8")
    return tmp_path


def _fake_wav(path: Path, seconds: float = 1.0):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * int(8000 * seconds))


def test_chunks_respect_paragraphs_and_limit():
    text = "One. Two is here.\n\n" + ("A long sentence that goes on " * 20) + "end."
    pieces = reader.chunk_text(text, limit=120)
    assert pieces[0] == "One. Two is here."
    assert all(len(p) <= 120 for p in pieces)
    assert "end." in pieces[-1]


def test_clean_text_drops_markdown_but_keeps_words():
    out = reader.clean_text("# Title\n\n**Bold** and [a link](http://x) and `code`\n- item")
    assert out == "Title\n\nBold and a link and code\nitem"


def test_html_keeps_article_not_menus():
    html = """<html><head><title>T</title><meta property="og:title" content="The Real Title"></head>
    <body><nav><p>Home About Contact</p></nav><article><h1>Heading</h1><p>First para.</p>
    <p>Second para.</p></article><footer><p>Copyright</p></footer><script>x()</script></body></html>"""
    title, text = reader.html_to_text(html)
    assert title == "The Real Title"
    assert text == "Heading\n\nFirst para.\n\nSecond para."


@pytest.mark.parametrize("url", ["http://127.0.0.1:5000/generate", "http://localhost:8123/",
                                 "http://192.168.1.5/", "file:///C:/x", "ftp://example.com"])
def test_fetch_refuses_local_addresses_and_odd_schemes(url):
    with pytest.raises(reader.ReaderError):
        reader.fetch_url(url)


def test_create_and_work_rerolls_a_flipped_piece(shelf, monkeypatch):
    item = reader.create("A test", "First piece here.\n\nSecond piece here.", "pasted", "text")
    assert item["status"] == "queued" and len(item["chunks"]) == 2

    seeds_tried = []

    def fake_render(text, voice, seed, speed, out):
        seeds_tried.append(seed)
        _fake_wav(out)

    # The first seed of the first piece "flips"; everything else is clean.
    calls = {"n": 0}

    def fake_clean(path):
        calls["n"] += 1
        return calls["n"] != 1

    def fake_mp3(wav, mp3):
        mp3.write_bytes(b"ID3")
        return 1.0

    monkeypatch.setattr(reader, "render_piece", fake_render)
    monkeypatch.setattr(reader, "voice_is_clean", fake_clean)
    monkeypatch.setattr(reader, "to_mp3", fake_mp3)

    assert reader.work_one() is True
    mid = reader.load(item["id"])
    assert mid["status"] == "rendering"
    assert mid["chunks"][0]["flips"] == 1 and mid["chunks"][0]["seed"] == reader.SEEDS[1]
    assert reader.work_one() is True
    done = reader.load(item["id"])
    assert done["status"] == "ready"
    assert reader.chunk_path(item["id"], 1).exists()
    assert not list((shelf / item["id"] / "chunks").glob("*.wav"))  # the wavs are tidied away
    assert reader.work_one() is False


def test_a_piece_that_always_breaks_stops_plainly_and_can_retry(shelf, monkeypatch):
    item = reader.create("", "Only one piece.", "pasted", "text")
    monkeypatch.setattr(reader, "render_piece", lambda t, v, s, sp, out: _fake_wav(out))
    monkeypatch.setattr(reader, "voice_is_clean", lambda p: False)
    reader.work_one()
    failed = reader.load(item["id"])
    assert failed["status"] == "failed" and "broke on every try" in failed["error"]
    assert reader.work_one() is False  # a failed reading isn't retried on its own
    assert reader.retry(item["id"])["status"] == "queued"


def test_position_is_clamped_and_saved(shelf):
    item = reader.create("", "One.\n\nTwo.\n\nThree.", "pasted", "text")
    assert reader.set_position(item["id"], 99, 3.5) == {"chunk": 2, "t": 3.5}
    assert reader.list_items()[0]["position"]["chunk"] == 2


def test_empty_text_and_bad_ids_are_refused(shelf):
    with pytest.raises(reader.ReaderError):
        reader.create("", "   \n\n  ", "pasted", "text")
    with pytest.raises(reader.ReaderError):
        reader.load("../../etc")


# --- The link fetcher refuses private addresses and slow pages ---

@pytest.mark.parametrize("addr", ["100.100.1.1", "127.0.0.1", "10.0.0.4", "192.168.1.5",
                                  "169.254.1.1", "::1", "::ffff:127.0.0.1", "fd00::1",
                                  "0.0.0.0", "224.0.0.1"])
def test_only_public_addresses_pass(addr):
    assert reader._address_is_public(addr) is False


@pytest.mark.parametrize("addr", ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"])
def test_public_addresses_do_pass(addr):
    assert reader._address_is_public(addr) is True


class _Sock:
    def __init__(self, peer):
        self._peer = peer

    def getpeername(self):
        return (self._peer, 443)


class _Conn:
    def __init__(self, peer):
        self.sock = _Sock(peer) if peer else None


class _Resp:
    def __init__(self, status=200, headers=None, peer="8.8.8.8", blocks=(b"<p>hi there</p>",)):
        self.status = status
        self.headers = headers or {}
        self.connection = _Conn(peer)
        self._blocks = iter(blocks)
        self.released = False

    def read1(self, _n, decode_content=None):
        return next(self._blocks, b"")

    def release_conn(self):
        self.released = True


class _Pool:
    def close(self):
        pass


def test_a_local_peer_is_refused_before_the_body():
    with pytest.raises(reader.ReaderError, match="inside the house"):
        reader._check_peer(_Resp(peer="127.0.0.1"))
    with pytest.raises(reader.ReaderError, match="couldn't check"):
        reader._check_peer(_Resp(peer=None))


def test_redirect_to_another_scheme_is_refused_in_plain_words(monkeypatch):
    monkeypatch.setattr(reader, "_open_pinned",
                        lambda url, deadline: (_Resp(302, {"location": "file:///C:/x"}), _Pool()))
    with pytest.raises(reader.ReaderError, match="isn't a web page"):
        reader.fetch_url("https://example.com/")


def test_a_dripping_page_hits_the_whole_fetch_deadline():
    def drip():
        while True:
            yield b"x"
    resp = _Resp(blocks=drip())
    with pytest.raises(reader.ReaderError, match="too long"):
        reader._read_body(resp, deadline=0.0)


@pytest.mark.parametrize("chunked", [False, True])
def test_a_real_drip_server_is_stopped_by_the_deadline(monkeypatch, chunked):
    """With a Content-Length, stream(65536) used to wait inside one block for 64 KB
    and never let the deadline run. A real socket, a byte every 0.2 s."""
    import socket
    import threading
    import time

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    stop = threading.Event()

    def serve():
        conn, _ = srv.accept()
        try:
            conn.recv(4096)
            head = ("HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n"
                    + ("Transfer-Encoding: chunked\r\n" if chunked else "Content-Length: 100000\r\n")
                    + "\r\n")
            conn.sendall(head.encode())
            while not stop.is_set():
                conn.sendall(b"1\r\nx\r\n" if chunked else b"x")
                time.sleep(0.2)
        except OSError:
            pass
        finally:
            conn.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    monkeypatch.setattr(reader, "_address_is_public", lambda addr: True)
    monkeypatch.setattr(reader, "FETCH_DEADLINE_S", 1.0)
    started = time.monotonic()
    try:
        with pytest.raises(reader.ReaderError, match="too long"):
            reader.fetch_url(f"http://127.0.0.1:{port}/drip")
    finally:
        stop.set()
        srv.close()
        t.join(timeout=3)
    assert time.monotonic() - started < 3.0


def test_fetch_follows_a_good_redirect_and_reads_the_page(monkeypatch):
    seen = []

    def fake_open(url, deadline):
        seen.append(url)
        if len(seen) == 1:
            return _Resp(301, {"location": "/story"}), _Pool()
        return _Resp(200, {"content-type": "text/html; charset=utf-8"},
                     blocks=(b"<article><p>The ferry leaves at noon.</p></article>",)), _Pool()
    monkeypatch.setattr(reader, "_open_pinned", fake_open)
    title, text = reader.fetch_url("https://example.com/")
    assert seen == ["https://example.com/", "https://example.com/story"]
    assert text == "The ferry leaves at noon."
