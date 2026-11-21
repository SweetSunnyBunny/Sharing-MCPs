"""REST: Document endpoints - upload and serve."""

import asyncio
import json
import logging
import mimetypes
import threading
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from config import (
    DOCUMENTS_DIR,
    DOCUMENT_ALLOWED_EXTENSIONS,
    DOCUMENT_MAX_SIZE_MB,
    TIMEZONE,
)
from services.docling_convert import CONVERTIBLE_EXTENSIONS, convert_and_save
from services.rate_limit import limiter

# Executable magic bytes to reject (PE/ELF binaries disguised as documents)
_EXECUTABLE_SIGNATURES = [
    b"MZ",        # Windows PE executable
    b"\x7fELF",   # Linux ELF executable
]


def _is_executable(data: bytes) -> bool:
    """Return True if data starts with a known executable header."""
    for sig in _EXECUTABLE_SIGNATURES:
        if data[:len(sig)] == sig:
            return True
    return False


log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/documents")
_sources_lock = threading.Lock()


def human_size(size_bytes: int) -> str:
    if size_bytes > 1048576:
        return f"{size_bytes / 1048576:.1f} MB"
    return f"{round(size_bytes / 1024)} KB"


def informative_filename(identity: str | None, ext: str) -> str:
    """Generate {identity}_{YYYYMMDD}_{HHMMSS}_{4hex}.{ext}."""
    tz = ZoneInfo(TIMEZONE)
    now = datetime.now(tz)
    ts = now.strftime("%Y%m%d_%H%M%S")
    short_id = uuid.uuid4().hex[:4]
    name = identity.lower() if identity else "unknown"
    return f"{name}_{ts}_{short_id}{ext}"


# ─── A shared piece is named by its title, and a re-share is not a new piece ──
#
# Without this, sharing the same markdown file again would make a fresh
# timestamped copy each time. For a markdown piece that opens with a `# Heading`:
#   - the copy is named {identity}_{YYYYMMDD}_{heading-slug}.md, so the folder
#     says what it is (media_tidy keys the maker off the "{identity}_" prefix);
#   - sharing the SAME bytes again reuses the file already there;
#   - sharing CHANGED bytes from the same source path is a new version
#     ({slug}_v2.md, _v3 ...), and one receipt row goes to the studio ledger
#     through append_made with the heading as its `title`;
#   - a different file with the same heading is a different piece and gets its
#     own stem: {slug}-{4 hex of its source path}. Source paths are remembered in
#     <docs_dir>/../studio/shared_doc_sources.json.
# Rules that keep the ledger honest:
#   - The sharer is not always the maker. A receipt is written ONLY when the
#     source sits inside one of that identity's making folders
#     (config.VAULT_MAKING_DIRS, an allow-list). Archived chats and canvases are
#     never counted as made.
#   - A path that merely turned up in a tool result is not a share:
#     services/cli_text_utils._extract_document_paths passes receipt=False.
#   - Accented letters fold to their base letter in slugs.
#   - The title is the first real line: only blank lines, HTML comments and a
#     closed YAML front-matter block may sit above the heading. A BOM is
#     swallowed (utf-8-sig).
#   - A lone --- is a horizontal rule, not front matter, unless it is the
#     first non-blank line and every line up to the closing --- looks like YAML.

_TITLED_EXTENSIONS = {".md", ".markdown"}
_MAX_VERSIONS = 50
_SOURCES_INDEX_NAME = "shared_doc_sources.json"


def _own_making(bonded: str) -> list[Path]:
    """The folders a companion's own made things live in: config.VAULT_MAKING_DIRS.

    An allow-list, never the whole room minus whatever was remembered to carve out.
    A room also holds what the app writes for its companion (conversations/,
    canvases/) and may hold things others wrote; none of that counts as made.
    """
    from config import VAULT_MAKING_DIRS
    return [Path(p) for p in VAULT_MAKING_DIRS.get(bonded, [])]


def _is_own_making(bonded: str, source: Path) -> bool:
    """True only when the source sits inside one of the companion's making folders."""
    return any(_is_inside(source, root) for root in _own_making(bonded))


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _sources_index_path(folder: Path) -> Path:
    return folder.parent / "studio" / _SOURCES_INDEX_NAME


def _read_sources(folder: Path) -> dict:
    try:
        data = json.loads(_sources_index_path(folder).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember_source(folder: Path, dest: Path, source_key: str) -> None:
    """Note which source path a placed file came from. A failure here never loses the document."""
    try:
        with _sources_lock:
            data = _read_sources(folder)
            data[dest.name] = source_key
            p = _sources_index_path(folder)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
            tmp.replace(p)
    except Exception:
        log.exception("Couldn't remember the source of %s", dest.name)


def _source_key(source: Path) -> str:
    try:
        return source.resolve().as_posix().lower()
    except OSError:
        return source.as_posix().lower()


def _first_heading(path: Path) -> str:
    """The text of the `# ` heading that opens the piece, or ''.

    The title is the first real line. Blank lines, HTML comments and a YAML
    front-matter block may sit above it, and a lone `---` (a horizontal rule) is
    skipped. Anything else there - prose, a code fence - means the file has no
    title, and a `# ` deeper down (a bash comment in a fence, a section after two
    lines of prose) is not promoted to one. Only the first 40 lines are read; a
    BOM is swallowed (utf-8-sig), since PowerShell's `>` writes one.
    """
    try:
        with path.open("r", encoding="utf-8-sig", errors="replace") as f:
            raw = [line for line in (f.readline() for _ in range(40)) if line]
    except OSError:
        return ""
    lines = [line.strip() for line in raw]
    i, n = 0, len(lines)
    while i < n:
        s = lines[i]
        if not s:
            i += 1
            continue
        if s.startswith("<!--"):
            while i < n and "-->" not in lines[i]:
                i += 1
            i += 1
            continue
        if s == "---":
            closing = _front_matter_end(raw, lines, i)
            i = closing + 1 if closing is not None else i + 1
            continue
        return s[2:].strip() if s.startswith("# ") else ""
    return ""


def _front_matter_end(raw: list[str], lines: list[str], start: int) -> int | None:
    """Index of the `---` that closes a YAML front-matter block opened at `start`,
    or None when that `---` is only a horizontal rule.

    Front matter must open on the first non-blank line, and every line inside it
    must look like YAML: `key: value`, a `- item`, or an indented continuation.
    A heading or prose between the fences means it was never front matter, so a
    rule lower in the body cannot swallow the title.
    """
    if any(lines[:start]):
        return None
    for j in range(start + 1, len(lines)):
        s = lines[j]
        if s == "---":
            return j
        if not s:
            continue
        if s.startswith("#") or not (":" in s or s.startswith("-") or raw[j][:1].isspace()):
            return None
    return None


def title_slug(title: str, limit: int = 50) -> str:
    """ASCII lowercase letters, digits and single hyphens - safe for serve_document.

    Accented letters fold to their base letter (Café -> cafe, Straße ->
    strasse) instead of vanishing into a hyphen.
    """
    import unicodedata
    out, dash = [], False
    for ch in unicodedata.normalize("NFKD", title or "").casefold():
        if unicodedata.combining(ch):
            continue
        if ch.isascii() and ch.isalnum():
            out.append(ch)
            dash = False
        elif not dash and out:
            out.append("-")
            dash = True
    return "".join(out).strip("-")[:limit].strip("-")


def _same_bytes(a: Path, b: Path) -> bool:
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        return a.read_bytes() == b.read_bytes()
    except OSError:
        return False


def place_shared_document(source: Path, identity: str | None,
                          now: datetime | None = None,
                          docs_dir: Path | None = None,
                          receipt: bool = True) -> tuple[Path, bool]:
    """Copy a document a companion shared into the documents folder; return (dest, copied).

    `docs_dir` is the caller's own DOCUMENTS_DIR (default: this module's), so each
    call site keeps writing exactly where it always did. `copied` is False when the
    same bytes under the same title were already there and that file was reused.
    `receipt=False` is for paths that merely turned up in a tool result (a Glob, a
    Read): the file still gets its tidy name and same-bytes reuse, but no ledger
    row, because nothing was shared. Raises OSError if the copy fails, same as
    shutil.copy2 did at the call sites.
    """
    import shutil

    folder = Path(docs_dir) if docs_dir is not None else DOCUMENTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    ext = source.suffix.lower()
    title = _first_heading(source) if ext in _TITLED_EXTENSIONS else ""
    slug = title_slug(title)
    who = (identity or "").strip()

    from config import BONDED_PACK
    bonded = next((b for b in BONDED_PACK if b.lower() == who.lower()), "")

    if not (slug and bonded):
        dest = folder / informative_filename(identity, ext)
        shutil.copy2(str(source), str(dest))
        return dest, True

    when = now or datetime.now(ZoneInfo(TIMEZONE))
    base = f"{bonded.lower()}_{when.strftime('%Y%m%d')}_{slug}"
    key = _source_key(source)
    known = _read_sources(folder)

    def _walk(stem: str) -> tuple[Path | None, Path | None, bool]:
        """(free slot, same-bytes file, a stranger owns this stem)."""
        for n in range(1, _MAX_VERSIONS + 1):
            candidate = folder / (f"{stem}{ext}" if n == 1 else f"{stem}_v{n}{ext}")
            if not candidate.exists():
                return candidate, None, False
            if _same_bytes(source, candidate):
                return None, candidate, False
            if known.get(candidate.name) != key:
                return None, None, True  # same title, different (or unknown) piece
        return None, None, False

    dest, twin, stranger = _walk(base)
    if stranger:
        import hashlib
        own = f"{base}-{hashlib.sha1(key.encode('utf-8')).hexdigest()[:4]}"
        dest, twin, _ = _walk(own)
    if twin is not None:
        return twin, False  # a re-share, not a new piece
    if dest is None:  # fifty versions in one day: fall back rather than overwrite
        dest = folder / informative_filename(identity, ext)
    shutil.copy2(str(source), str(dest))
    _remember_source(folder, dest, key)

    if not receipt:
        return dest, True  # it turned up in a tool result; nobody shared it
    if not _is_own_making(bonded, source):
        log.info("No ledger receipt for %s: not from one of %s's making folders "
                 "(config.VAULT_MAKING_DIRS), so sharing it is not evidence the companion made it",
                 dest.name, bonded)
        return dest, True
    try:
        from services.studio_ledger import LedgerRefused, append_made
        append_made(str(dest), bonded, road="hand", title=title,
                    source=f"shared in a reply from {source.name}",
                    made_from=[source.resolve().as_posix()])
    except LedgerRefused as e:
        log.info("No ledger receipt for %s: %s", dest.name, e)
    except Exception:  # a receipt must never cost the document
        log.exception("Ledger receipt failed for %s", dest.name)
    return dest, True


@router.post("/upload")
@limiter.limit("10/minute")
async def upload_document(request: Request, file: UploadFile = File(...)):
    """Upload a document. Returns {doc_id, filename, original_name, size_display, url}."""
    if not file.filename:
        return JSONResponse(status_code=400, content={"error": "No filename"})

    ext = Path(file.filename).suffix.lower()
    if ext not in DOCUMENT_ALLOWED_EXTENSIONS:
        return JSONResponse(
            status_code=400,
            content={"error": f"File type {ext} not allowed"},
        )

    try:
        data = await file.read()
    finally:
        await file.close()
    if len(data) > DOCUMENT_MAX_SIZE_MB * 1024 * 1024:
        return JSONResponse(
            status_code=400,
            content={"error": f"File too large (max {DOCUMENT_MAX_SIZE_MB}MB)"},
        )

    if _is_executable(data):
        return JSONResponse(
            status_code=400,
            content={"error": "Executable files are not allowed"},
        )

    doc_id = uuid.uuid4().hex[:12]
    filename = f"{doc_id}{ext}"
    DOCUMENTS_DIR.mkdir(parents=True, exist_ok=True)
    filepath = DOCUMENTS_DIR / filename
    filepath.write_bytes(data)

    log.info("Document uploaded: %s -> %s (%d bytes)", file.filename, filename, len(data))

    # Auto-convert PDF/DOCX/ODT/PPTX to markdown companion via docling
    converted = False
    if ext in CONVERTIBLE_EXTENSIONS:
        md_path = await asyncio.to_thread(convert_and_save, filepath)
        converted = md_path is not None

    return JSONResponse(
        content={
            "doc_id": doc_id,
            "filename": filename,
            "original_name": file.filename,
            "size_display": human_size(len(data)),
            "url": f"/api/documents/file/{filename}",
            "converted_to_markdown": converted,
        }
    )


@router.get("/file/{filename}")
async def serve_document(filename: str):
    """Serve a stored document file."""
    safe_name = "".join(c for c in filename if c.isalnum() or c in "-_.")
    if ".." in safe_name or "/" in safe_name or "\\" in safe_name:
        return JSONResponse(status_code=400, content={"error": "Invalid filename"})

    filepath = DOCUMENTS_DIR / safe_name
    if not filepath.exists():
        return JSONResponse(status_code=404, content={"error": "Document not found"})

    media_type = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
    return FileResponse(
        filepath,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename={safe_name}",
            "Cache-Control": "public, max-age=31536000, immutable",
        },
    )
