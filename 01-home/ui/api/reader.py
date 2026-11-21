"""Routes for the Reader (behind the login, like every /api/ path).

# ANAM GUIDE: READER ROUTES
# What: GET    /api/reader/items                    the readings, newest first
#       POST   /api/reader/url        {url, title?}  read a web page (or a PDF link)
#       POST   /api/reader/text       {title, text}  read pasted words
#       POST   /api/reader/upload     multipart file pdf / txt / md / html
#       GET    /api/reader/item/{id}                 one reading, every piece's words
#       GET    /api/reader/item/{id}/piece/{n}       that piece's mp3 (once it's made)
#       POST   /api/reader/item/{id}/position {chunk, t}   where reading stopped
#       POST   /api/reader/item/{id}/retry           try a failed reading again
#       DELETE /api/reader/item/{id}                 take it off the shelf
# Called by: static/reader.html (/reader). Logic: services/reader_service.py.
# Doors: never add these to the public list in core/middleware.py. The link fetch
#   refuses the house's own addresses (reader_service.fetch_url).
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from services import reader_service as reader

router = APIRouter(prefix="/api/reader")

MAX_UPLOAD = 40 * 1024 * 1024


def _err(exc: Exception, code: int = 400):
    return JSONResponse(status_code=code, content={"error": str(exc)})


class UrlBody(BaseModel):
    url: str
    title: str = ""


class TextBody(BaseModel):
    title: str = ""
    text: str


class PositionBody(BaseModel):
    chunk: int
    t: float = 0.0


@router.get("/items")
def reader_items():
    reader.ensure_worker()
    return {"items": reader.list_items()}


@router.post("/url")
def reader_url(body: UrlBody):
    try:
        title, text = reader.fetch_url(body.url)
        item = reader.create(body.title or title, text, source=body.url.strip(), kind="link")
    except reader.ReaderError as exc:
        return _err(exc)
    except Exception as exc:  # noqa: BLE001 - network trouble, in plain words
        return _err(f"I couldn't open that page: {exc.__class__.__name__}")
    return reader.summary(item)


@router.post("/text")
def reader_text(body: TextBody):
    try:
        item = reader.create(body.title, body.text, source="pasted", kind="text")
    except reader.ReaderError as exc:
        return _err(exc)
    return reader.summary(item)


@router.post("/upload")
def reader_upload(file: UploadFile = File(...)):
    data = file.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        return _err("That file is too big for me (40 MB at most).")
    name = file.filename or "file"
    ext = Path(name).suffix.lower()
    try:
        if ext == ".pdf":
            title, text = Path(name).stem, reader.pdf_to_text(data)
        elif ext in (".html", ".htm"):
            title, text = reader.html_to_text(data.decode("utf-8", errors="replace"))
            title = title or Path(name).stem
        elif ext in (".txt", ".md", ".markdown", ""):
            title, text = Path(name).stem, data.decode("utf-8", errors="replace")
        else:
            return _err("I can read PDF, text, markdown and web-page files so far.")
        item = reader.create(title, text, source=name, kind=ext.lstrip(".") or "txt")
    except reader.ReaderError as exc:
        return _err(exc)
    return reader.summary(item)


@router.get("/item/{item_id}")
def reader_item(item_id: str):
    try:
        item = reader.load(item_id)
    except reader.ReaderError as exc:
        return _err(exc, 404)
    reader.ensure_worker()
    return reader.summary(item) | {
        "chunks": [{"text": c["text"], "ready": bool(c["file"]), "seconds": c["seconds"]}
                   for c in item["chunks"]]}


@router.get("/item/{item_id}/piece/{n}")
def reader_piece(item_id: str, n: int):
    try:
        path = reader.chunk_path(item_id, n)
    except reader.ReaderError as exc:
        return _err(exc, 404)
    return FileResponse(path, media_type="audio/mpeg",
                        headers={"Cache-Control": "private, max-age=86400"})


@router.post("/item/{item_id}/position")
def reader_position(item_id: str, body: PositionBody):
    try:
        return reader.set_position(item_id, body.chunk, body.t)
    except reader.ReaderError as exc:
        return _err(exc, 404)


@router.post("/item/{item_id}/retry")
def reader_retry(item_id: str):
    try:
        return reader.summary(reader.retry(item_id))
    except reader.ReaderError as exc:
        return _err(exc, 404)


@router.delete("/item/{item_id}")
def reader_delete(item_id: str):
    try:
        reader.delete(item_id)
    except reader.ReaderError as exc:
        return _err(exc, 404)
    return {"deleted": item_id}
