#!/usr/bin/env python
"""
print_book.py: turn one HTML or Markdown document into printable PDFs.
Good for small books, zines and picture booklets.

Outputs:
  <name>_press.pdf    trim + bleed + crop marks, the file for a print shop.
  <name>_read.pdf     trim size, no marks, the file to read on a screen.
  <name>_booklet.pdf  (--booklet) imposed two-up for saddle stitch: print double
                      sided, flip on the short edge, fold, staple. Blank pages
                      are added at the back when the count isn't a multiple of 4.
  <name>_pNN.png      one small picture per page of the read copy. LOOK at them.
                      A shorter rebuild deletes its own leftover higher pNN files.
  <name>_preflight.json  what the PDFs really are, read back from the files:
                      page count, page size, TrimBox/BleedBox, every font and
                      whether it is embedded, the lowest effective image DPI.

The preflight only warns, it never stops a build. Warnings are printed too, so a
low-resolution picture or an unembedded font shows up before anything is printed.

Usage (with the app's Python, from the app folder):
    python tools/print_book.py <input.html|.md> <out_dir> [--name book]
        [--size 5.5in,8.5in] [--bleed 3mm] [--booklet] [--sheet letter|a4]
        [--look-width 500] [--min-dpi 200] [--no-press] [--no-read]
        [--made-by Atlas] [--made-for Owner] [--draft]

--made-by records each PDF in the studio ledger; leave it off for test runs.
To print the booklet yourself: double sided, flip on the SHORT edge, at actual size.
Most desktop printers leave a thin white margin on full-bleed pages; the press copy
does not have one.

Full-page art with bleed: use a named @page rule and size the background to the
trim plus twice the bleed, in real units (5.5in x 8.5in with 3mm bleed shown):
    @page cover { margin: 0; background: url(art.png) center / 145.7mm 221.9mm no-repeat; }
then put `page: cover` on a block on that page. Things that do not work:
  - `center / cover` is measured from the trim, so the bleed area shows only the
    background colour. It looks right on screen; check the pixels.
  - calc() inside that background may hang the engine on full-size pages. Unconfirmed:
    documents without calc() have hung once too and then printed on a second try.
  - an absolutely positioned <img> at -3mm does not reach into the bleed either.
Keep text at least 3mm inside the trim. If text in a picture sits closer to its edge,
enlarge the canvas rather than cropping.

The engine is vivliostyle-cli at a pinned version in its own folder (PRINT_DOOR_DIR,
default <ANAM_MEDIA_TOOLS_DIR>/print-door; AGPL-3.0, run as a separate program and
not linked into this code), with Node (PRINT_DOOR_NODE) and an installed Chrome
(PRINT_DOOR_CHROME), run headless in a temporary profile so your normal browser is
left alone. To install or reinstall it:
    cd <PRINT_DOOR_DIR> && npm install --ignore-scripts --save-exact @vivliostyle/cli@11.4.0

Safety: only feed this documents you wrote yourself. Treat text copied from
elsewhere as untrusted and rewrite it first; never pass it HTML from another site.
  - The engine runs the document's own scripts in Chrome.
  - It always sets --disable-web-security. A script in a document can therefore
    read the app's unauthenticated local pages (such as /health) and reach the
    internet. file:/// reads are blocked, and /api/ routes refuse it because the
    temporary profile has no login cookie or key. Markdown input is untested.
  - Its default is --no-sandbox. This tool passes --sandbox so Chrome's sandbox
    stays on, and a test checks that engine_command keeps doing so.
  - Run npm audit --omit=dev in the engine folder: the pinned version has known findings.

Not supported: PDF/X and CMYK, which need Ghostscript. The press file is RGB, which
most online print services accept and convert; check with the printer before a
large order.
Tests: tests/test_print_book.py.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import fitz  # PyMuPDF

_TOOLS_HOME = (Path(os.environ["ANAM_MEDIA_TOOLS_DIR"]) if os.environ.get("ANAM_MEDIA_TOOLS_DIR") else Path.home() / "anam-tools")
ENGINE_DIR = Path(os.environ.get("PRINT_DOOR_DIR") or _TOOLS_HOME / "print-door")
NODE = Path(os.environ.get("PRINT_DOOR_NODE") or "node")
CHROME = Path(
    os.environ.get("PRINT_DOOR_CHROME", "C:/Program Files/Google/Chrome/Application/chrome.exe")
)
ENGINE_TIMEOUT_S = 120

POINTS = {"in": 72.0, "mm": 72.0 / 25.4, "cm": 72.0 / 2.54, "pt": 1.0, "px": 0.75}
SHEETS = {"letter": (612.0, 792.0), "a4": (595.28, 841.89)}


def length_to_points(text: str) -> float:
    """'5.5in' or '3mm' -> points. A bare number is refused: units are the whole point."""
    match = re.fullmatch(r"\s*([0-9]*\.?[0-9]+)\s*(in|mm|cm|pt|px)\s*", text)
    if not match:
        raise ValueError(f"Can't read a length from {text!r}; use e.g. 5.5in or 3mm.")
    return float(match.group(1)) * POINTS[match.group(2)]


def parse_size(text: str) -> tuple[float, float]:
    parts = text.split(",")
    if len(parts) != 2:
        raise ValueError(f"Size needs width,height, e.g. 5.5in,8.5in (got {text!r}).")
    return length_to_points(parts[0]), length_to_points(parts[1])


def saddle_stitch_order(page_count: int) -> tuple[int, list[tuple[int | None, int | None]]]:
    """Which pages share each printed side. Returns (padded_count, sides).

    Pages are numbered from 1; None is a blank. Each tuple is (left, right) as the
    side comes off the printer, front then back, sheet by sheet from the outside in.
    """
    if page_count < 1:
        raise ValueError("A booklet needs at least one page.")
    padded = page_count + (-page_count % 4)

    def real(number: int) -> int | None:
        return number if number <= page_count else None

    sides: list[tuple[int | None, int | None]] = []
    for sheet in range(padded // 4):
        sides.append((real(padded - 2 * sheet), real(1 + 2 * sheet)))
        sides.append((real(2 + 2 * sheet), real(padded - 1 - 2 * sheet)))
    return padded, sides


def make_booklet(read_pdf: Path, out_pdf: Path, sheet: str = "letter") -> dict:
    """Impose the read copy two-up. Pages keep their true size unless the sheet is too small."""
    if sheet not in SHEETS:
        raise ValueError(f"Unknown sheet {sheet!r}; use one of {sorted(SHEETS)}.")
    long_side, short_side = max(SHEETS[sheet]), min(SHEETS[sheet])
    half_width, height = long_side / 2, short_side
    source = fitz.open(read_pdf)
    target = fitz.open()
    try:
        padded, sides = saddle_stitch_order(source.page_count)
        scale = 1.0
        for page in source:
            scale = min(scale, half_width / page.rect.width, height / page.rect.height)
        for left, right in sides:
            side = target.new_page(width=long_side, height=short_side)
            for number, x0 in ((left, 0.0), (right, half_width)):
                if number is None:
                    continue
                rect = source[number - 1].rect
                width, tall = rect.width * scale, rect.height * scale
                # Inner edges meet at the fold, so the book opens without a gutter gap.
                left_edge = x0 + half_width - width if x0 == 0.0 else x0
                top = (height - tall) / 2
                side.show_pdf_page(
                    fitz.Rect(left_edge, top, left_edge + width, top + tall),
                    source,
                    number - 1,
                )
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        target.save(out_pdf, garbage=3, deflate=True)
        return {
            "sides": len(sides),
            "sheets": len(sides) // 2,
            "blank_pages_added": padded - source.page_count,
            "scale": round(scale, 4),
            "sheet": sheet,
        }
    finally:
        source.close()
        target.close()


def _box(rect) -> list[float]:
    return [round(value, 2) for value in (rect.x0, rect.y0, rect.x1, rect.y1)]


def preflight(pdf_path: Path, min_dpi: float = 200.0) -> dict:
    """Read the finished PDF back. Everything reported here came from the file."""
    doc = fitz.open(pdf_path)
    try:
        fonts: dict[str, bool] = {}
        images: list[dict] = []
        sizes = set()
        for index, page in enumerate(doc):
            sizes.add((round(page.rect.width, 1), round(page.rect.height, 1)))
            for font in page.get_fonts(full=False):
                # get_fonts: (xref, ext, type, basefont, name, encoding); ext "n/a" = not embedded.
                fonts[font[3]] = fonts.get(font[3], True) and font[1] != "n/a"
            for info in page.get_image_info():
                x0, y0, x1, y1 = info["bbox"]
                width_in, height_in = abs(x1 - x0) / 72.0, abs(y1 - y0) / 72.0
                if width_in < 0.05 or height_in < 0.05:
                    continue
                images.append(
                    {
                        "page": index + 1,
                        "pixels": [info["width"], info["height"]],
                        "dpi": round(min(info["width"] / width_in, info["height"] / height_in)),
                    }
                )
        first = doc[0] if doc.page_count else None
        report = {
            "file": pdf_path.name,
            "pages": doc.page_count,
            "page_sizes_pt": sorted(sizes),
            "trim_box": _box(first.trimbox) if first else None,
            "bleed_box": _box(first.bleedbox) if first else None,
            "media_box": _box(first.mediabox) if first else None,
            "fonts": fonts,
            "lowest_image_dpi": min((item["dpi"] for item in images), default=None),
            "images": images,
        }
    finally:
        doc.close()

    warnings = []
    if report["pages"] == 0:
        warnings.append("The PDF has no pages.")
    missing = [name for name, embedded in fonts.items() if not embedded]
    if missing:
        warnings.append(f"Fonts not embedded (a printer may swap them): {', '.join(missing)}")
    for item in report["images"]:
        if item["dpi"] < min_dpi:
            warnings.append(
                f"Page {item['page']}: a {item['pixels'][0]}x{item['pixels'][1]} picture prints "
                f"at {item['dpi']} dpi, under {min_dpi:.0f}. It may look soft on paper."
            )
    if len(report["page_sizes_pt"]) > 1:
        warnings.append(f"Mixed page sizes: {report['page_sizes_pt']}")
    report["warnings"] = warnings
    return report


def engine_command(source: Path, out_pdf: Path, size: str, bleed: str | None) -> list[str]:
    command = [
        str(NODE),
        str(ENGINE_DIR / "node_modules" / "@vivliostyle" / "cli" / "dist" / "cli.js"),
        "build",
        source.name,
        "-o",
        str(out_pdf.resolve()),
        "-s",
        size,
        "--executable-browser",
        str(CHROME),
        "--log-level",
        "silent",
        "--timeout",
        str(ENGINE_TIMEOUT_S),
        "--host",
        "127.0.0.1",
        "--sandbox",  # the engine's default is --no-sandbox; see SAFETY above
    ]
    if source.suffix.lower() in {".html", ".htm"}:
        command.append("--single-doc")
    if bleed:
        command += ["--crop-marks", "--bleed", bleed]
    return command


def run_engine(source: Path, out_pdf: Path, size: str, bleed: str | None) -> None:
    for required in (NODE, CHROME, ENGINE_DIR):
        if not required.exists():
            raise FileNotFoundError(f"print_book needs {required}; see this file's header.")
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "NO_COLOR": "1", "PATH": f"{NODE.parent}{os.pathsep}{os.environ.get('PATH', '')}"}
    # The engine's own --timeout does not always stop a stuck document, so this
    # timeout is the one that counts. Old output is removed first so a failed run
    # never leaves an earlier PDF that looks like this run's result.
    out_pdf.unlink(missing_ok=True)
    process = subprocess.Popen(
        engine_command(source, out_pdf, size, bleed),
        cwd=source.parent,  # relative art and stylesheet paths resolve from the document
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        stdout, stderr = process.communicate(timeout=ENGINE_TIMEOUT_S + 30)
    except subprocess.TimeoutExpired as exc:
        stop_process_tree(process)
        raise RuntimeError(
            f"vivliostyle hung on {source.name} and was stopped after {ENGINE_TIMEOUT_S + 30} s. "
            "The cause is unknown; try again. A calc() in an @page background may be "
            "involved, though documents without one have also hung once and then printed."
        ) from exc
    if process.returncode != 0 or not out_pdf.exists():
        tail = (stderr or stdout or "").strip()[-1500:]
        raise RuntimeError(f"vivliostyle failed on {source.name} (exit {process.returncode}):\n{tail}")


def stop_process_tree(process: subprocess.Popen) -> None:
    """Stop the engine AND the headless Chrome it started. Killing node alone orphans Chrome."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True,
            check=False,
        )
    else:
        process.kill()
    try:
        process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()


def render_look_pages(pdf_path: Path, out_dir: Path, name: str, width_px: int) -> list[str]:
    doc = fitz.open(pdf_path)
    written = []
    try:
        for index, page in enumerate(doc):
            zoom = width_px / page.rect.width
            target = out_dir / f"{name}_p{index + 1:02d}.png"
            page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False).save(target)
            written.append(target.name)
    finally:
        doc.close()
    # When a rebuild has fewer pages, remove the leftover higher-numbered page
    # pictures so they are not mistaken for part of the book. Only this name's
    # own pNN files are touched.
    own_page = re.compile(re.escape(name) + r"_p(\d{2,})\.png")
    for stale in out_dir.glob(f"{name}_p*.png"):
        match = own_page.fullmatch(stale.name)
        if match and int(match.group(1)) > len(written):
            stale.unlink()
    return written


def build(
    source: Path,
    out_dir: Path,
    name: str = "book",
    size: str = "5.5in,8.5in",
    bleed: str = "3mm",
    booklet: bool = False,
    sheet: str = "letter",
    look_width: int = 500,
    min_dpi: float = 200.0,
    press: bool = True,
    read: bool = True,
    made_by: str = "",
    made_for: str = "",
    draft: bool | None = None,
) -> dict:
    if not source.exists():
        raise FileNotFoundError(f"No document at {source}.")
    parse_size(size)
    length_to_points(bleed)
    if booklet and not read:
        raise ValueError("--booklet is imposed from the read copy, so it can't be used with --no-read.")
    if sheet not in SHEETS:
        raise ValueError(f"Unknown sheet {sheet!r}; use one of {sorted(SHEETS)}.")
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    report: dict = {"source": str(source), "size": size, "bleed": bleed}

    if press:
        press_pdf = out_dir / f"{name}_press.pdf"
        run_engine(source, press_pdf, size, bleed)
        report["press"] = preflight(press_pdf, min_dpi)
    if read:
        read_pdf = out_dir / f"{name}_read.pdf"
        run_engine(source, read_pdf, size, None)
        report["read"] = preflight(read_pdf, min_dpi)
        report["look_pages"] = render_look_pages(read_pdf, out_dir, name, look_width)
        if booklet:
            report["booklet"] = make_booklet(read_pdf, out_dir / f"{name}_booklet.pdf", sheet)

    if made_by:
        report["receipts"] = write_receipts(out_dir, name, source, made_by, made_for, draft)
    (out_dir / f"{name}_preflight.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return report


def write_receipts(
    out_dir: Path, name: str, source: Path, made_by: str, made_for: str, draft: bool | None
) -> dict:
    """Record each PDF in the studio ledger. A refused or failed entry is reported, never fatal."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from services import studio_ledger

    receipts: dict = {}
    for suffix in ("press", "read", "booklet"):
        pdf = out_dir / f"{name}_{suffix}.pdf"
        if not pdf.exists():
            continue
        try:
            row = studio_ledger.append_made(
                str(pdf),
                made_by=made_by,
                made_for=made_for,
                road="other",  # no "print" road in MADE_ROADS yet; source says what made it
                source=f"tools/print_book.py, {suffix} copy of {source.name}",
                draft=draft,
                made_from=[str(source)],
                title=name,
            )
            receipts[suffix] = "written" if row.get("written") else "already on the ledger"
        except Exception as exc:  # a locked ledger must not cost the finished PDFs
            receipts[suffix] = f"not written: {type(exc).__name__}: {exc}"
    return receipts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Turn an HTML or Markdown document into printable PDFs.")
    parser.add_argument("source", type=Path)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--name", default="book")
    parser.add_argument("--size", default="5.5in,8.5in")
    parser.add_argument("--bleed", default="3mm")
    parser.add_argument("--booklet", action="store_true")
    parser.add_argument("--sheet", default="letter", choices=sorted(SHEETS))
    parser.add_argument("--look-width", type=int, default=500)
    parser.add_argument("--min-dpi", type=float, default=200.0)
    parser.add_argument("--no-press", action="store_true")
    parser.add_argument("--no-read", action="store_true")
    parser.add_argument("--made-by", default="", help="your name; writes a studio ledger receipt per PDF")
    parser.add_argument("--made-for", default="")
    parser.add_argument("--draft", action="store_true", help="mark the ledger receipts as a draft")
    args = parser.parse_args(argv)
    report = build(
        args.source,
        args.out_dir,
        name=args.name,
        size=args.size,
        bleed=args.bleed,
        booklet=args.booklet,
        sheet=args.sheet,
        look_width=args.look_width,
        min_dpi=args.min_dpi,
        press=not args.no_press,
        read=not args.no_read,
        made_by=args.made_by,
        made_for=args.made_for,
        draft=True if args.draft else (False if args.made_by else None),
    )
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for key in ("press", "read"):
        if key in report:
            part = report[key]
            print(
                f"{part['file']}: {part['pages']} pages, sizes {part['page_sizes_pt']} pt, "
                f"trim {part['trim_box']}, bleed {part['bleed_box']}, "
                f"{len(part['fonts'])} fonts, lowest image {part['lowest_image_dpi']} dpi"
            )
    if "booklet" in report:
        print(f"booklet: {report['booklet']}")
    if "receipts" in report:
        print(f"ledger: {report['receipts']}")
    warned = False
    for key in ("press", "read"):
        for warning in report.get(key, {}).get("warnings", []):
            print(f"WARNING ({key}): {warning}")
            warned = True
    if not warned:
        print("Preflight clean. Now LOOK at the pages.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
