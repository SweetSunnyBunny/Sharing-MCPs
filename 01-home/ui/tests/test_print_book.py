"""tools/print_book.py: the print tool (Vivliostyle), checked by reading back the real PDFs."""
import importlib.util
import io
from pathlib import Path

import pytest
from PIL import Image

fitz = pytest.importorskip("fitz")

_PATH = Path(__file__).resolve().parent.parent / "tools" / "print_book.py"
_spec = importlib.util.spec_from_file_location("print_book", _PATH)
print_book = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(print_book)


def _numbered_pdf(path, pages, width=396, height=612):
    doc = fitz.open()
    for number in range(1, pages + 1):
        page = doc.new_page(width=width, height=height)
        page.insert_text((40, 60), f"PAGE{number}", fontsize=20)
    doc.save(path)
    doc.close()
    return path


@pytest.mark.parametrize(
    "text,points",
    [("1in", 72.0), ("25.4mm", 72.0), ("2.54cm", 72.0), ("12pt", 12.0), ("4px", 3.0)],
)
def test_lengths_convert_to_points(text, points):
    assert print_book.length_to_points(text) == pytest.approx(points)


@pytest.mark.parametrize("bad", ["5.5", "in", "", "5.5 miles"])
def test_a_length_without_a_real_unit_is_refused(bad):
    with pytest.raises(ValueError):
        print_book.length_to_points(bad)


def test_eight_pages_impose_as_a_real_saddle_stitch():
    padded, sides = print_book.saddle_stitch_order(8)
    assert padded == 8
    assert sides == [(8, 1), (2, 7), (6, 3), (4, 5)]


def test_short_books_are_padded_with_blanks_at_the_back():
    padded, sides = print_book.saddle_stitch_order(6)
    assert padded == 8
    assert sides == [(None, 1), (2, None), (6, 3), (4, 5)]


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5, 7, 8, 11, 12, 16, 30])
def test_every_page_lands_exactly_once_and_facing_pages_sum_right(count):
    padded, sides = print_book.saddle_stitch_order(count)
    assert padded % 4 == 0 and padded >= count
    seen = [number for side in sides for number in side if number is not None]
    assert sorted(seen) == list(range(1, count + 1))
    # On any sheet of a folded booklet, the two page numbers on a side add to padded + 1.
    assert len(sides) * 2 == padded
    for sheet in range(padded // 4):
        for side in sides[sheet * 2 : sheet * 2 + 2]:
            if None not in side:
                assert side[0] + side[1] == padded + 1


def test_booklet_puts_the_right_page_on_the_right_half(tmp_path):
    source = _numbered_pdf(tmp_path / "in.pdf", 8)
    out = tmp_path / "booklet.pdf"
    info = print_book.make_booklet(source, out, "letter")
    assert info["sides"] == 4 and info["sheets"] == 2 and info["blank_pages_added"] == 0
    doc = fitz.open(out)
    try:
        assert doc.page_count == 4
        first = doc[0]
        assert (first.rect.width, first.rect.height) == (792, 612)
        fold = first.rect.width / 2
        left_half = first.get_text(clip=fitz.Rect(0, 0, fold, 612))
        right_half = first.get_text(clip=fitz.Rect(fold, 0, 792, 612))
        assert "PAGE8" in left_half and "PAGE1" in right_half
        assert "PAGE1" not in left_half
    finally:
        doc.close()


def test_booklet_pages_meet_at_the_fold(tmp_path):
    # Half-letter fits letter exactly; a narrower page must still touch the fold on both sides.
    source = _numbered_pdf(tmp_path / "in.pdf", 4, width=300, height=500)
    out = tmp_path / "booklet.pdf"
    assert print_book.make_booklet(source, out)["scale"] == 1.0
    doc = fitz.open(out)
    try:
        boxes = [info for info in doc[0].get_text("words")]
        assert boxes  # the words landed somewhere
        # PAGE4 starts 40pt in from its page's left edge, which sits 300pt left of the fold.
        page4 = next(word for word in boxes if word[4] == "PAGE4")
        assert page4[0] == pytest.approx(396 - 300 + 40, abs=1)
        page1 = next(word for word in boxes if word[4] == "PAGE1")
        assert page1[0] == pytest.approx(396 + 40, abs=1)
    finally:
        doc.close()


def test_booklet_scales_down_a_page_too_big_for_the_sheet(tmp_path):
    source = _numbered_pdf(tmp_path / "in.pdf", 4, width=612, height=792)
    out = tmp_path / "booklet.pdf"
    info = print_book.make_booklet(source, out, "letter")
    # A letter page into half a letter sheet: width is what binds, 396pt of 612pt.
    assert info["scale"] == pytest.approx(396 / 612, abs=0.001)


def test_preflight_reads_the_low_dpi_picture_and_says_so(tmp_path):
    buffer = io.BytesIO()
    Image.new("RGB", (100, 100), (200, 30, 30)).save(buffer, "PNG")
    path = tmp_path / "soft.pdf"
    doc = fitz.open()
    page = doc.new_page(width=396, height=612)
    page.insert_image(fitz.Rect(0, 0, 144, 144), stream=buffer.getvalue())  # 100px over 2in
    doc.save(path)
    doc.close()
    report = print_book.preflight(path, min_dpi=200)
    assert report["pages"] == 1
    assert report["lowest_image_dpi"] == 50
    assert any("50 dpi" in warning for warning in report["warnings"])


def test_preflight_is_quiet_about_a_sharp_picture(tmp_path):
    buffer = io.BytesIO()
    Image.new("RGB", (600, 600), (30, 30, 200)).save(buffer, "PNG")
    path = tmp_path / "sharp.pdf"
    doc = fitz.open()
    page = doc.new_page(width=396, height=612)
    page.insert_image(fitz.Rect(0, 0, 144, 144), stream=buffer.getvalue())  # 600px over 2in
    doc.save(path)
    doc.close()
    report = print_book.preflight(path, min_dpi=200)
    assert report["lowest_image_dpi"] == 300
    assert report["warnings"] == []


def test_preflight_names_a_font_that_is_not_embedded(tmp_path):
    path = tmp_path / "base14.pdf"
    _numbered_pdf(path, 1)  # insert_text with the default Helvetica doesn't embed it
    report = print_book.preflight(path)
    assert report["fonts"] and not all(report["fonts"].values())
    assert any("not embedded" in warning for warning in report["warnings"])


def test_preflight_notices_mixed_page_sizes(tmp_path):
    path = tmp_path / "mixed.pdf"
    doc = fitz.open()
    doc.new_page(width=396, height=612)
    doc.new_page(width=612, height=792)
    doc.save(path)
    doc.close()
    assert any("Mixed page sizes" in warning for warning in print_book.preflight(path)["warnings"])


def test_engine_command_only_asks_for_marks_on_the_press_copy():
    source = Path("C:/x/book.html")
    press = print_book.engine_command(source, Path("C:/x/p.pdf"), "5.5in,8.5in", "3mm")
    read = print_book.engine_command(source, Path("C:/x/r.pdf"), "5.5in,8.5in", None)
    assert "--crop-marks" in press and "3mm" in press
    assert "--crop-marks" not in read and "--bleed" not in read
    assert "--single-doc" in press and "--single-doc" in read


def test_engine_keeps_chrome_sandbox_on_for_every_copy():
    """The engine's default is --no-sandbox, so the tool must always ask for the sandbox."""
    for source in (Path("C:/x/book.html"), Path("C:/x/book.md")):
        for bleed in ("3mm", None):
            command = print_book.engine_command(source, Path("C:/x/p.pdf"), "A5", bleed)
            assert "--sandbox" in command
            assert "--no-sandbox" not in command


def test_markdown_is_not_treated_as_a_single_html_document():
    command = print_book.engine_command(Path("C:/x/book.md"), Path("C:/x/p.pdf"), "A5", None)
    assert "--single-doc" not in command


def test_a_missing_document_is_refused_before_the_engine_starts(tmp_path):
    with pytest.raises(FileNotFoundError):
        print_book.build(tmp_path / "nope.html", tmp_path)


def test_booklet_without_a_read_copy_is_refused_up_front(tmp_path):
    source = tmp_path / "a.html"
    source.write_text("<p>hi</p>", encoding="utf-8")
    with pytest.raises(ValueError):
        print_book.build(source, tmp_path / "out", booklet=True, read=False)


_ENGINE_READY = (
    print_book.NODE.exists()
    and print_book.CHROME.exists()
    and (print_book.ENGINE_DIR / "node_modules" / "@vivliostyle" / "cli" / "dist" / "cli.js").exists()
)


@pytest.mark.skipif(not _ENGINE_READY, reason="print engine isn't installed on this machine")
def test_real_build_has_true_trim_bleed_and_page_count(tmp_path):
    source = tmp_path / "book.html"
    source.write_text(
        "<!doctype html><html><head><meta charset='utf-8'><title>t</title><style>"
        "@page { size: 5.5in 8.5in; margin: 15mm; }"
        "section { break-after: page; }"
        "</style></head><body>"
        "<section>one</section><section>two</section><section>three</section>"
        "</body></html>",
        encoding="utf-8",
    )
    report = print_book.build(source, tmp_path / "out", name="t", booklet=True)
    assert report["read"]["pages"] == 3
    assert report["press"]["pages"] == 3
    width, height = report["read"]["page_sizes_pt"][0]
    assert (width, height) == pytest.approx((396, 612), abs=1)
    # The press copy is bigger than the trim, and its TrimBox says where the trim is.
    press_width, press_height = report["press"]["page_sizes_pt"][0]
    assert press_width > width and press_height > height
    trim = report["press"]["trim_box"]
    assert trim[2] - trim[0] == pytest.approx(396, abs=1)
    assert trim[3] - trim[1] == pytest.approx(612, abs=1)
    bleed = report["press"]["bleed_box"]
    assert bleed[2] - bleed[0] == pytest.approx(396 + 2 * 3 * 72 / 25.4, abs=1)
    assert report["booklet"]["blank_pages_added"] == 1
    assert len(report["look_pages"]) == 3
    assert (tmp_path / "out" / "t_booklet.pdf").exists()
    assert (tmp_path / "out" / "t_preflight.json").exists()


def test_a_hung_engine_is_stopped_with_its_whole_tree_and_says_so(tmp_path, monkeypatch):
    source = tmp_path / "a.html"
    source.write_text("<p>hi</p>", encoding="utf-8")
    stale = tmp_path / "out.pdf"
    stale.write_bytes(b"last run's good pdf")
    stopped = []

    class Hung:
        pid = 4242
        returncode = None

        def communicate(self, timeout=None):
            raise print_book.subprocess.TimeoutExpired("vivliostyle", timeout)

    monkeypatch.setattr(print_book.subprocess, "Popen", lambda *a, **k: Hung())
    monkeypatch.setattr(print_book, "stop_process_tree", lambda process: stopped.append(process.pid))
    for name in ("NODE", "CHROME", "ENGINE_DIR"):
        monkeypatch.setattr(print_book, name, tmp_path)
    with pytest.raises(RuntimeError, match="hung"):
        print_book.run_engine(source, stale, "5.5in,8.5in", None)
    assert stopped == [4242]
    # A failed run must not leave the old PDF looking like this run's result.
    assert not stale.exists()


@pytest.mark.skipif(not _ENGINE_READY, reason="print engine isn't installed on this machine")
def test_full_page_art_really_reaches_the_bleed_edge(tmp_path):
    Image.new("RGB", (600, 900), (220, 20, 20)).save(tmp_path / "red.png")
    source = tmp_path / "bleed.html"
    source.write_text(
        "<!doctype html><html><head><meta charset='utf-8'><title>t</title><style>"
        "@page { size: 5.5in 8.5in; margin: 15mm; }"
        "@page c { margin: 0; background: #00f url(red.png) center / 145.7mm 221.9mm no-repeat; }"
        ".c { page: c; } section { break-after: page; }"
        "</style></head><body><section class='c'></section><section>two</section></body></html>",
        encoding="utf-8",
    )
    print_book.build(source, tmp_path / "out", name="b", read=False)
    doc = fitz.open(tmp_path / "out" / "b_press.pdf")
    try:
        page = doc[0]
        bleed = page.bleedbox
        pixels = page.get_pixmap(dpi=144)

        def at(x, y):
            return pixels.pixel(int(x * 2), int(y * 2))

        mid_x, mid_y = (bleed.x0 + bleed.x1) / 2, (bleed.y0 + bleed.y1) / 2
        red = (220, 20, 20)
        assert at(bleed.x0 + 1.5, mid_y) == red, "left bleed shows the background, not the art"
        assert at(bleed.x1 - 1.5, mid_y) == red, "right bleed shows the background, not the art"
        assert at(mid_x, bleed.y0 + 1.5) == red, "top bleed shows the background, not the art"
        assert at(mid_x, bleed.y1 - 1.5) == red, "bottom bleed shows the background, not the art"
    finally:
        doc.close()


def test_receipts_cover_each_pdf_and_a_refusal_is_reported_not_fatal(tmp_path, monkeypatch):
    from services import studio_ledger

    for suffix in ("press", "read"):
        (tmp_path / f"b_{suffix}.pdf").write_bytes(b"%PDF-")
    calls = []

    def fake_append(path, **kwargs):
        calls.append((Path(path).name, kwargs))
        if "press" in path:
            raise studio_ledger.LedgerRefused("nope")
        return {"row": {}, "written": True}

    monkeypatch.setattr(studio_ledger, "append_made", fake_append)
    result = print_book.write_receipts(tmp_path, "b", Path("book.html"), "Atlas", "Owner", False)
    assert [name for name, _ in calls] == ["b_press.pdf", "b_read.pdf"]  # no booklet was made
    assert result["read"] == "written"
    assert result["press"].startswith("not written")
    assert calls[1][1]["made_by"] == "Atlas" and calls[1][1]["made_for"] == "Owner"


def test_scratch_builds_write_no_receipt(tmp_path, monkeypatch):
    source = tmp_path / "a.html"
    source.write_text("<p>hi</p>", encoding="utf-8")
    monkeypatch.setattr(print_book, "run_engine", lambda *a, **k: None)
    monkeypatch.setattr(print_book, "preflight", lambda *a, **k: {})
    monkeypatch.setattr(print_book, "render_look_pages", lambda *a, **k: [])
    monkeypatch.setattr(
        print_book, "write_receipts", lambda *a, **k: pytest.fail("a scratch run touched the ledger")
    )
    report = print_book.build(source, tmp_path / "out", name="s")
    assert "receipts" not in report


def test_a_shorter_rebuild_clears_its_own_stale_look_pages(tmp_path):
    # A book that shrinks from 10 pages to 3 must not leave the old p09 and p10
    # look pages in out/, where they would look exactly like part of the book.
    out = tmp_path / "out"
    out.mkdir()
    for n in (9, 10):
        (out / f"kit_p{n:02d}.png").write_bytes(b"old")
    other = out / "other_p09.png"
    other.write_bytes(b"not ours")
    keep = out / "kit_p09_notes.png"
    keep.write_bytes(b"not a look page")
    pdf = _numbered_pdf(tmp_path / "kit.pdf", 3)

    written = print_book.render_look_pages(pdf, out, "kit", 200)

    assert written == ["kit_p01.png", "kit_p02.png", "kit_p03.png"]
    assert not (out / "kit_p09.png").exists()
    assert not (out / "kit_p10.png").exists()
    assert other.exists() and keep.exists()
