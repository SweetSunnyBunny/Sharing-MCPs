"""Small pieces every studio module shares: refusals, option words, paths, ffmpeg and clocks."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from . import config

AUDIO_EXT = {".mp3", ".wav", ".m4a", ".flac", ".ogg"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
DEFAULT_MAKER = "companion"


class StudioRefused(ValueError):
    """Nothing was started or written. The message says why, plainly."""


# ── who is making this ─────────────────────────────────────────────────────

def maker(identity) -> str:
    """The free-text "who is making this" label. Any name works; blank is "companion".

    It is only a label: it names the maker's work folder and is written on job records.
    It never grants or limits anything."""
    name = re.sub(r"\s+", " ", str(identity or "")).strip()[:40]
    return name or DEFAULT_MAKER


def slug(text, limit: int = 60) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    return s[:limit]


def dash_slug(text, limit: int = 60) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return s[:limit].strip("-")


# ── option words ───────────────────────────────────────────────────────────

def plain_word(value, default: str = "") -> str:
    """One option word as every check reads it: trimmed and lower case, so "Kinetic",
    " pills " and "FADE" are all taken. Every closed-word option goes through this door."""
    word = str("" if value is None else value).strip().lower()
    return word or str(default or "").strip().lower()


def check_word(value, allowed, what: str, default: str = "") -> str:
    word = plain_word(value, default)
    if word not in allowed:
        shown = ", ".join(w if w else '"" (none)' for w in allowed)
        raise StudioRefused(f"{what} should be one of {shown}, not '{value}'.")
    return word


# ── paths ──────────────────────────────────────────────────────────────────

def inside(path: Path, roots) -> bool:
    try:
        p = Path(path).resolve()
    except OSError:
        return False
    for root in roots:
        try:
            p.relative_to(Path(root).resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def readable(path_text, what: str = "file") -> Path:
    """A file the studio may read: it exists and sits inside one of the configured read roots."""
    raw = str(path_text or "").strip().strip('"')
    if not raw:
        raise StudioRefused(f"Name the {what}.")
    p = Path(raw).expanduser()
    try:
        p = p.resolve()
    except OSError:
        raise StudioRefused(f"I can't read the path {raw}.") from None
    if not p.is_file():
        raise StudioRefused(f"There is no {what} at {p}.")
    s = config.load()
    if not inside(p, s.read_roots()):
        raise StudioRefused(f"{p} is outside the folders the studio reads. Add its folder to "
                            f"extra_read_dirs in studio.config.json if it should be readable.")
    return p


def writable(path: Path) -> Path:
    """Refuse any write outside STUDIO_HOME and the output folder."""
    s = config.load()
    if not inside(Path(path), s.write_roots()):
        raise StudioRefused(f"{path} is outside STUDIO_HOME and the output folder; the studio never writes there.")
    return Path(path)


def unused(path: Path) -> Path:
    """The studio never overwrites: an existing file is refused, and a new one's folder is made."""
    path = writable(Path(path))
    if path.exists():
        raise StudioRefused(f"{path.name} already exists, and the studio never overwrites. Give it a new name.")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def next_free(folder: Path, stem: str, ext: str) -> Path:
    """stem.ext, else stem_2.ext, stem_3.ext ... (never an existing file)."""
    folder = writable(Path(folder))
    folder.mkdir(parents=True, exist_ok=True)
    candidate = folder / f"{stem}{ext}"
    n = 2
    while candidate.exists():
        candidate = folder / f"{stem}_{n}{ext}"
        n += 1
    return candidate


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def write_json(path: Path, data) -> None:
    path = writable(Path(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ── running tools ──────────────────────────────────────────────────────────

def run(cmd: list[str], timeout: int = 120, cwd: str | None = None, env: dict | None = None
        ) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, cwd=cwd, env=env, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise StudioRefused(f"{cmd[0]} isn't installed or isn't on PATH (set its path in studio.config.json).") from None


def ffmpeg() -> str:
    return config.load().ffmpeg


def ffprobe_json(path: Path) -> dict:
    proc = run([config.load().ffprobe, "-v", "error", "-print_format", "json", "-show_format",
                "-show_streams", str(path)])
    if proc.returncode != 0:
        raise StudioRefused(f"ffprobe couldn't read {Path(path).name}: {proc.stderr.strip()[-300:]}")
    return json.loads(proc.stdout or "{}")


def seconds_of(path: Path) -> float:
    try:
        return round(float(ffprobe_json(path).get("format", {}).get("duration") or 0), 3)
    except (TypeError, ValueError, StudioRefused):
        return 0.0


def below_normal_priority() -> None:
    """Run gently, so a long separation or render never slows the rest of the computer."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x00004000)
        else:
            os.nice(10)
    except Exception:
        pass   # being polite is best-effort


# ── clocks ─────────────────────────────────────────────────────────────────

_CLOCK_TEXT = re.compile(r"^\s*(?:(\d+):)?(\d{1,2}):(\d{1,2}(?:\.\d+)?)\s*$|^\s*(\d+(?:\.\d+)?)\s*s?\s*$")


def parse_clock(value, what: str = "time") -> float | None:
    """'3:03', '3:03.5', '1:02:03', '183' or 183.5 -> seconds. Blank -> None. Anything else refused."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise StudioRefused(f"{what} should be a time like 3:03 or seconds, not {value}.")
    if isinstance(value, (int, float)):
        if value < 0:
            raise StudioRefused(f"{what} can't be negative.")
        return float(value)
    m = _CLOCK_TEXT.match(str(value))
    if not m:
        raise StudioRefused(f"{what} should be a time like 3:03, 3:03.5 or seconds, not '{value}'.")
    if m.group(4) is not None:
        return float(m.group(4))
    hours = int(m.group(1) or 0)
    minutes, secs = int(m.group(2)), float(m.group(3))
    if secs >= 60:
        raise StudioRefused(f"{what} '{value}' has more than 59 seconds.")
    return hours * 3600 + minutes * 60 + secs


def clock(t: float) -> str:
    """m:ss"""
    t = max(0.0, float(t))
    return f"{int(t // 60)}:{int(t % 60):02d}"


def clock_tenths(t: float) -> str:
    """m:ss.s"""
    t = max(0.0, round(float(t), 1))
    return f"{int(t // 60)}:{t % 60:04.1f}"
