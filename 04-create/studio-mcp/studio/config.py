"""Every setting the studio reads, in one place.

Settings come from three layers, later ones winning:

1. the defaults below, all inside one folder, ``STUDIO_HOME``;
2. ``studio.config.json`` (in ``STUDIO_HOME``, or wherever ``STUDIO_CONFIG`` points);
3. environment variables (``STUDIO_*``), handy in an MCP client's ``env`` block.

A relative path in the config file or an environment variable is read from ``STUDIO_HOME``.
Lists in environment variables are separated by the platform's path separator
(``;`` on Windows, ``:`` on macOS and Linux).

The studio only ever WRITES inside ``STUDIO_HOME`` and the configured ``output_dir``.
It reads songs, pictures and clips from the folders named here (``read_roots()``).
"""

from __future__ import annotations

import json
import os
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HOME = Path.home() / "companion-studio"
HYPERFRAMES_VERSION = "0.8.78"
LANDINGS = ("finished", "per_song")

# key in studio.config.json -> environment variable
ENV_NAMES = {
    "music_dirs": "STUDIO_MUSIC_DIRS",
    "song_folders_dirs": "STUDIO_SONG_FOLDERS_DIRS",
    "output_dir": "STUDIO_OUTPUT_DIR",
    "landing": "STUDIO_LANDING",
    "finished_folder_name": "STUDIO_FINISHED_FOLDER_NAME",
    "figures_dir": "STUDIO_FIGURES_DIR",
    "extra_read_dirs": "STUDIO_EXTRA_READ_DIRS",
    "media_python": "STUDIO_MEDIA_PYTHON",
    "separator_model_dir": "STUDIO_SEPARATOR_MODEL_DIR",
    "beat_checkpoint": "STUDIO_BEAT_CHECKPOINT",
    "ffmpeg": "STUDIO_FFMPEG",
    "ffprobe": "STUDIO_FFPROBE",
    "hyperframes": "STUDIO_HYPERFRAMES",
    "hyperframes_browser": "HYPERFRAMES_BROWSER_PATH",
    "node_dir": "STUDIO_NODE_DIR",
    "font_file": "STUDIO_FONT_FILE",
    "depthflow_python": "STUDIO_DEPTHFLOW_PYTHON",
    "depthflow_weights": "STUDIO_DEPTHFLOW_WEIGHTS",
    "clawd_kit": "STUDIO_CLAWD_KIT",
    "clawd_playwright": "STUDIO_CLAWD_PLAYWRIGHT",
    "clawd_chromium": "STUDIO_CLAWD_CHROMIUM",
    "on_job_done": "STUDIO_ON_JOB_DONE",
}
LIST_KEYS = {"music_dirs", "song_folders_dirs", "extra_read_dirs"}
PATH_KEYS = {"output_dir", "figures_dir", "media_python", "separator_model_dir", "node_dir",
             "font_file", "depthflow_python", "depthflow_weights", "clawd_kit", "clawd_playwright",
             "clawd_chromium"}
COMMAND_KEYS = {"hyperframes", "on_job_done"}


@dataclass
class Settings:
    home: Path
    config_file: Path
    music_dirs: list[Path] = field(default_factory=list)
    song_folders_dirs: list[Path] = field(default_factory=list)
    output_dir: Path = Path()
    landing: str = "finished"
    finished_folder_name: str = "finished_music_videos"
    figures_dir: Path = Path()
    extra_read_dirs: list[Path] = field(default_factory=list)
    media_python: Path | None = None
    separator_model_dir: Path = Path()
    beat_checkpoint: str = "final0"
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    hyperframes: list[str] = field(default_factory=list)
    hyperframes_browser: str = ""
    node_dir: Path | None = None
    font_file: Path | None = None
    depthflow_python: Path | None = None
    depthflow_weights: Path | None = None
    clawd_kit: Path | None = None
    clawd_playwright: Path | None = None
    clawd_chromium: Path | None = None
    on_job_done: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    # ── folders the studio owns (all inside home) ──
    @property
    def timing_dir(self) -> Path:
        """Song timing caches: one folder per song, plain JSON / .lrc / markdown."""
        return self.home / "timing"

    @property
    def projects_dir(self) -> Path:
        """HyperFrames projects (hf-lyric-*, hf-mv-*, hf-figure-*), each with its own out/."""
        return self.home / "projects"

    @property
    def jobs_dir(self) -> Path:
        return self.home / "jobs"

    @property
    def work_root(self) -> Path:
        return self.home / "work"

    @property
    def holding_dir(self) -> Path:
        """What studio_tidy took away: kept for HOLDING_DAYS, then emptied by time."""
        return self.home / "holding"

    @property
    def finished_dir(self) -> Path:
        return self.output_dir / self.finished_folder_name

    def work_dir(self, maker: str) -> Path:
        from .common import slug
        folder = self.work_root / (slug(maker) or "companion")
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def read_roots(self) -> list[Path]:
        """Every folder the studio may READ from. Writes stay inside home and output_dir."""
        roots = [self.home, self.output_dir, self.figures_dir, PACKAGE_ROOT / "examples",
                 *self.music_dirs, *self.song_folders_dirs, *self.extra_read_dirs]
        seen, out = set(), []
        for r in roots:
            try:
                key = str(Path(r).resolve()).lower() if sys.platform == "win32" else str(Path(r).resolve())
            except OSError:
                continue
            if key not in seen:
                seen.add(key)
                out.append(Path(r))
        return out

    def write_roots(self) -> list[Path]:
        return [self.home, self.output_dir]

    def hyperframes_env(self) -> dict:
        """The environment HyperFrames runs in: the node folder first on PATH, an optional browser."""
        env = dict(os.environ)
        if self.node_dir:
            env["PATH"] = str(self.node_dir) + os.pathsep + env.get("PATH", "")
        if self.hyperframes_browser:
            env["HYPERFRAMES_BROWSER_PATH"] = self.hyperframes_browser
        return env

    def public_summary(self) -> dict:
        """What --check-config and studio_status print. Paths only; never a secret (there are none)."""
        def p(x):
            return str(x) if x else ""
        return {
            "home": p(self.home), "config_file": p(self.config_file),
            "config_file_found": self.config_file.is_file(),
            "music_dirs": [p(x) for x in self.music_dirs],
            "song_folders_dirs": [p(x) for x in self.song_folders_dirs],
            "output_dir": p(self.output_dir), "landing": self.landing,
            "finished_dir": p(self.finished_dir), "figures_dir": p(self.figures_dir),
            "extra_read_dirs": [p(x) for x in self.extra_read_dirs],
            "media_python": p(self.media_python), "separator_model_dir": p(self.separator_model_dir),
            "beat_checkpoint": self.beat_checkpoint, "ffmpeg": self.ffmpeg, "ffprobe": self.ffprobe,
            "hyperframes": " ".join(self.hyperframes), "hyperframes_browser": self.hyperframes_browser,
            "node_dir": p(self.node_dir), "font_file": p(self.font_file),
            "depthflow_python": p(self.depthflow_python), "depthflow_weights": p(self.depthflow_weights),
            "clawd_kit": p(self.clawd_kit), "clawd_playwright": p(self.clawd_playwright),
            "clawd_chromium": p(self.clawd_chromium),
            "on_job_done": " ".join(self.on_job_done),
            "problems": list(self.problems),
        }


def _home() -> Path:
    raw = os.environ.get("STUDIO_HOME", "").strip().strip('"')
    return Path(raw).expanduser().resolve() if raw else DEFAULT_HOME


def _path(value, home: Path) -> Path:
    p = Path(str(value).strip().strip('"')).expanduser()
    return (p if p.is_absolute() else home / p).resolve()


def _command(value) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value if str(v)]
    text = str(value or "").strip()
    if not text:
        return []
    return shlex.split(text, posix=(sys.platform != "win32"))


def _list(value, home: Path) -> list[Path]:
    if isinstance(value, list):
        items = value
    else:
        items = [x for x in str(value or "").split(os.pathsep) if x.strip()]
    return [_path(x, home) for x in items if str(x).strip()]


_CACHE: Settings | None = None


def load(refresh: bool = False) -> Settings:
    """The settings, read once per process (refresh=True reads them again; tests do)."""
    global _CACHE
    if _CACHE is not None and not refresh:
        return _CACHE
    home = _home()
    cfg_raw = os.environ.get("STUDIO_CONFIG", "").strip().strip('"')
    cfg_file = _path(cfg_raw, home) if cfg_raw else home / "studio.config.json"
    problems: list[str] = []
    data: dict = {}
    if cfg_file.is_file():
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                problems.append(f"{cfg_file.name} should hold one JSON object; it was ignored.")
                data = {}
        except (OSError, ValueError) as exc:
            problems.append(f"{cfg_file.name} could not be read ({exc}); it was ignored.")
            data = {}
    unknown = sorted(k for k in data if k not in ENV_NAMES and not k.startswith("_"))
    if unknown:
        problems.append(f"Unknown setting(s) in {cfg_file.name}: {', '.join(unknown)} (ignored).")
    for key, env in ENV_NAMES.items():
        if os.environ.get(env, "").strip():
            data[key] = os.environ[env].strip()

    s = Settings(home=home, config_file=cfg_file, problems=problems)
    s.music_dirs = _list(data.get("music_dirs", "music"), home)
    s.song_folders_dirs = _list(data.get("song_folders_dirs", "song-folders"), home)
    s.output_dir = _path(data.get("output_dir", "videos"), home)
    landing = str(data.get("landing", "finished")).strip().lower() or "finished"
    if landing not in LANDINGS:
        problems.append(f"landing should be one of {', '.join(LANDINGS)}, not '{landing}'; using finished.")
        landing = "finished"
    s.landing = landing
    name = str(data.get("finished_folder_name", "finished_music_videos")).strip()
    if not name or any(c in name for c in '/\\:') or name in (".", ".."):
        problems.append("finished_folder_name should be one plain folder name; using finished_music_videos.")
        name = "finished_music_videos"
    s.finished_folder_name = name
    s.figures_dir = _path(data.get("figures_dir", "figures"), home)
    s.extra_read_dirs = _list(data.get("extra_read_dirs", ""), home)
    for key in ("media_python", "node_dir", "font_file", "depthflow_python", "depthflow_weights",
                "clawd_kit", "clawd_playwright", "clawd_chromium"):
        raw = data.get(key, "")
        setattr(s, key, _path(raw, home) if str(raw or "").strip() else None)
    s.separator_model_dir = _path(data.get("separator_model_dir", "models/audio-separator"), home)
    ckpt = str(data.get("beat_checkpoint", "final0")).strip() or "final0"
    # beat_this takes a short name ("final0") or a path to a .ckpt file
    s.beat_checkpoint = ckpt if ("/" not in ckpt and "\\" not in ckpt and not ckpt.endswith(".ckpt")) \
        else str(_path(ckpt, home))
    s.ffmpeg = str(data.get("ffmpeg", "ffmpeg")).strip() or "ffmpeg"
    s.ffprobe = str(data.get("ffprobe", "ffprobe")).strip() or "ffprobe"
    s.hyperframes = _command(data.get("hyperframes", "")) or ["npx", "--yes", f"hyperframes@{HYPERFRAMES_VERSION}"]
    s.hyperframes_browser = str(data.get("hyperframes_browser", "")).strip()
    s.on_job_done = _command(data.get("on_job_done", ""))
    _CACHE = s
    return s


def ensure_home(s: Settings | None = None) -> Settings:
    """Make the studio's own folders (never anything outside home and output_dir)."""
    s = s or load()
    for folder in (s.home, s.timing_dir, s.projects_dir, s.jobs_dir, s.work_root, s.output_dir,
                   s.figures_dir, *[d for d in s.music_dirs if _is_inside(d, s.home)],
                   *[d for d in s.song_folders_dirs if _is_inside(d, s.home)]):
        folder.mkdir(parents=True, exist_ok=True)
    return s


def _is_inside(path: Path, root: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False
