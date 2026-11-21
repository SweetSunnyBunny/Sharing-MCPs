"""Anam configuration: identity colours, paths and runtime settings."""

import os
import re
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent


def _load_env_stack() -> None:
    """Load shared path env first, then local overrides."""
    seen: set[Path] = set()
    configured_shared = os.environ.get("ANAM_SHARED_ENV_FILE", "").strip()
    candidates = []
    if configured_shared:
        candidates.append(Path(configured_shared).expanduser())
    candidates.extend(
        [
            Path.home() / ".config" / "anam" / "paths.env",
            Path.home() / ".anam-paths.env",
            BASE_DIR / ".env.paths.local",
            BASE_DIR / ".env.paths",
            BASE_DIR / ".env.local",
            BASE_DIR / ".env",
        ]
    )
    for candidate in candidates:
        candidate = candidate.resolve()
        if candidate in seen or not candidate.exists():
            continue
        load_dotenv(candidate)
        seen.add(candidate)


_load_env_stack()


PATH_CONFIG: dict[str, dict[str, str]] = {}
ANAM_ENV = (os.environ.get("ANAM_ENV", "development").strip().lower() or "development")
IS_PRODUCTION = ANAM_ENV in {"prod", "production"}


def _env_path(env_name: str, default: str) -> Path:
    raw = os.environ.get(env_name, "").strip()
    path = Path(raw) if raw else Path(default)
    PATH_CONFIG[env_name] = {
        "path": str(path),
        "source": "env" if raw else "default",
    }
    return path


DATA_DIR = _env_path("ANAM_DATA_DIR", str(BASE_DIR / "data"))
PROMPTS_DIR = BASE_DIR / "prompts"
STATIC_DIR = BASE_DIR / "static"
DEFAULT_EXTERNAL_MCP_ROOT = BASE_DIR.parent
DEFAULT_SHARING_MCP_ROOT = BASE_DIR.parent
EXTERNAL_MCP_ROOT = _env_path("ANAM_EXTERNAL_MCP_ROOT", str(DEFAULT_EXTERNAL_MCP_ROOT))
SHARING_MCP_ROOT = _env_path("ANAM_SHARING_MCP_ROOT", str(DEFAULT_SHARING_MCP_ROOT))

# Anam owns its wellness and dashboard state. Memories live in cloud Qualia.
RITUALS_DIR = DATA_DIR / "wellness"

MODES_DIR = PROMPTS_DIR / "modes"
PACK_DIR = _env_path("ANAM_PACK_DIR", str(DATA_DIR / "pack"))
# Optional PolyGlot (.pgd) dictionary of custom household words.
# services/house_tongue_voice.py reads its pronunciations so voices say those
# words the way you say them. A missing file simply means no respelling.
HOUSE_TONGUE_PGD = _env_path("ANAM_HOUSE_TONGUE_PGD", str(DATA_DIR / "house-tongue.pgd"))
DISCORD_SERVER_MAP_PATH = _env_path(
    "ANAM_DISCORD_SERVER_MAP_PATH", str(DATA_DIR / "discord" / "server_map.json")
)
YOUTUBE_MUSIC_DIR = _env_path("ANAM_YOUTUBE_MUSIC_DIR", str(DATA_DIR / "youtube-music"))
YOUTUBE_MUSIC_CREDENTIALS_PATH = _env_path(
    "ANAM_YOUTUBE_MUSIC_CREDENTIALS_PATH", str(YOUTUBE_MUSIC_DIR / "credentials.json")
)
YOUTUBE_MUSIC_TOKEN_PATH = _env_path(
    "ANAM_YOUTUBE_MUSIC_TOKEN_PATH", str(YOUTUBE_MUSIC_DIR / "token.pickle")
)
GMAIL_MCP_DIR = _env_path("ANAM_GMAIL_MCP_DIR", str(SHARING_MCP_ROOT / "gmail-mcp"))
GMAIL_CREDENTIALS_PATH = _env_path(
    "ANAM_GMAIL_CREDENTIALS_PATH", str(GMAIL_MCP_DIR / "auth" / "client_secret.json")
)
GMAIL_TOKEN_PATH = _env_path(
    "ANAM_GMAIL_TOKEN_PATH", str(GMAIL_MCP_DIR / "auth" / "token.pickle")
)
GDRIVE_MCP_DIR = _env_path("ANAM_GDRIVE_MCP_DIR", str(SHARING_MCP_ROOT / "gdrive-mcp"))
GDRIVE_CREDENTIALS_PATH = _env_path(
    "ANAM_GDRIVE_CREDENTIALS_PATH", str(GDRIVE_MCP_DIR / "auth" / "client_secret.json")
)
GDRIVE_TOKEN_PATH = _env_path(
    "ANAM_GDRIVE_TOKEN_PATH", str(GDRIVE_MCP_DIR / "auth" / "token.pickle")
)

# Overridable so the test suite can point at a throwaway DB: pytest must
# never run migrations against the live anam.db (tests/conftest.py sets this).
DB_PATH = _env_path("ANAM_DB_PATH", str(DATA_DIR / "anam.db"))
# Nightly backups of anam.db, the single file holding every conversation.
# Point ANAM_DB_BACKUP_DIR outside the data/ folder so one disk problem cannot
# take both. Pruned to the newest ANAM_DB_BACKUP_KEEP copies.
DB_BACKUP_DIR = _env_path(
    "ANAM_DB_BACKUP_DIR", str(DATA_DIR / "backups")
)
DB_BACKUP_KEEP = max(1, int(os.environ.get("ANAM_DB_BACKUP_KEEP", "1") or "1"))
# Optional local backup of a cloud Qualia memory store. latest.json = the
# newest VERIFIED copy; last_run.json = the most recent attempt, good or bad.
# Read by the backup_alarm context hook (services/backup_alarm.py), which
# speaks up only when the copy is old or the last run failed.
QUALIA_BACKUP_DIR = _env_path("ANAM_QUALIA_BACKUP_DIR", str(DATA_DIR / "qualia-backups"))
QUALIA_BACKUP_LATEST_PATH = QUALIA_BACKUP_DIR / "latest.json"
QUALIA_BACKUP_LAST_RUN_PATH = QUALIA_BACKUP_DIR / "last_run.json"
VOICE_DIR = DATA_DIR / "voice"
VOICE_VAULT_DIR = _env_path(
    "ANAM_VOICE_VAULT_DIR", str(DATA_DIR / "voice-archive")
)
VOICE_ALEXA_ARCHIVE_DIR = _env_path(
    "ANAM_VOICE_ALEXA_ARCHIVE_DIR", str(DATA_DIR / "alexa-archive")
)


def _dotenv_value(key: str):
    """The value the app's own .env file gives `key`, or None if the line is absent."""
    try:
        for line in (BASE_DIR / ".env").read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s.startswith(key + "="):
                return s.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return None


_kokoro_from_env_file = _dotenv_value("KOKORO_FASTAPI_URL")
KOKORO_FASTAPI_URL = (
    _kokoro_from_env_file if _kokoro_from_env_file is not None
    else os.environ.get("KOKORO_FASTAPI_URL", "http://127.0.0.1:8880")
).strip().rstrip("/")
KOKORO_FASTAPI_TIMEOUT = max(
    5.0, float(os.environ.get("KOKORO_FASTAPI_TIMEOUT", "300") or "300")
)
IMAGES_DIR = DATA_DIR / "images"
IMAGE_MAX_SIZE_MB = 10
IMAGE_MAX_DIMENSION = 1536

# Generated videos that other tools save here; the app only serves them.
VIDEOS_DIR = DATA_DIR / "videos"
PACK_VIDEOS_DIR = _env_path("ANAM_PACK_VIDEOS_DIR", str(DATA_DIR / "video-archive"))
IMAGE_ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
DOCUMENTS_DIR = DATA_DIR / "documents"
DOCUMENT_MAX_SIZE_MB = 100
DOCUMENT_ALLOWED_EXTENSIONS = {
    ".pdf",
    ".txt",
    ".md",
    ".csv",
    ".json",
    ".doc",
    ".docx",
    ".odt",
    ".pptx",
    ".xlsx",
    ".py",
    ".js",
    ".zip",
    ".skill",
    # Videos, watched through video_watch (frames and transcript)
    ".mp4",
    ".mov",
    ".webm",
    ".mkv",
    ".avi",
}
AUDIO_DIR = DATA_DIR / "audio"
AUDIO_MAX_SIZE_MB = 50
AUDIO_ALLOWED_EXTENSIONS = {
    ".mp3",
    ".wav",
    ".m4a",
    ".ogg",
    ".oga",
    ".opus",
    ".flac",
    ".webm",
    ".aac",
}
# Mime-type lookup for the file we hand Groq Whisper. Order matters only for
# extensions Groq's API might quibble about; the common cases (mp3/wav/m4a)
# all just work.
AUDIO_MIME_BY_EXT = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".flac": "audio/flac",
    ".webm": "audio/webm",
    ".aac": "audio/aac",
}

# Local Claude skills import (auto-injected into prompts when relevant)
CLAUDE_SKILLS_DIR = _env_path("ANAM_CLAUDE_SKILLS_DIR", str(Path.home() / ".claude" / "skills"))
HERMES_SKILLS_DIR = _env_path(
    "ANAM_HERMES_SKILLS_DIR",
    str(Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "hermes" / "hermes-agent" / "skills"),
)
# Which Hermes skills may be offered, by folder name, comma separated, for
# example ANAM_HERMES_SKILLS_ALLOWLIST=systematic-debugging,test-driven-development.
# Empty (the default) offers none.
_DEFAULT_HERMES_SKILLS = ""
HERMES_SKILLS_ALLOWLIST = frozenset(
    name.strip().lower()
    for name in os.environ.get("ANAM_HERMES_SKILLS_ALLOWLIST", _DEFAULT_HERMES_SKILLS).split(",")
    if name.strip()
)
SKILLS_INJECTION_ENABLED = os.environ.get(
    "ANAM_SKILLS_INJECTION_ENABLED", "true"
).strip().lower() in {"1", "true", "yes"}
SKILLS_INJECTION_MAX_ACTIVE = int(os.environ.get("ANAM_SKILLS_MAX_ACTIVE", "3"))
SKILLS_INJECTION_MAX_CHARS_PER_SKILL = int(
    os.environ.get("ANAM_SKILLS_MAX_CHARS_PER_SKILL", "7000")
)
SKILLS_INJECTION_MAX_TOTAL_CHARS = int(
    os.environ.get("ANAM_SKILLS_MAX_TOTAL_CHARS", "18000")
)
SKILLS_INJECTION_EXCERPT_CHARS = int(
    os.environ.get("ANAM_SKILLS_EXCERPT_CHARS", "1200")
)
SKILLS_CATALOG_MAX_TOTAL_CHARS = int(
    os.environ.get("ANAM_SKILLS_CATALOG_MAX_CHARS", "6500")
)
SKILLS_CATALOG_MAX_DESC_CHARS = int(
    os.environ.get("ANAM_SKILLS_CATALOG_DESC_CHARS", "90")
)
SKILLS_CATALOG_MAX_ITEMS = int(
    os.environ.get("ANAM_SKILLS_CATALOG_MAX_ITEMS", "120")
)

# Time
TIMEZONE = os.environ.get("ANAM_TIMEZONE", "").strip() or "UTC"  # an IANA name, e.g. "Europe/Dublin"


def _is_loopback_url(url: str) -> bool:
    if not url:
        return False
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host in {"localhost", "127.0.0.1", "::1"}


# Server
HOST = "0.0.0.0"


def _env_port(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        port = int(raw) if raw else default
    except ValueError:
        return default
    return port if 0 < port < 65536 else default


# The one port setting. scripts/anam_gateway_mcp.py and the terminal launchers
# read the same ANAM_PORT, so setting it in .env moves all of them together.
PORT = _env_port("ANAM_PORT", 8790)
PUBLIC_BASE_URL = os.environ.get("ANAM_PUBLIC_URL", "").rstrip("/")

# CDN for static assets (icons, backgrounds, portraits).
# When set, decorative images load from CDN instead of through the tunnel.
# Leave empty to serve everything locally (default).
CDN_BASE_URL = os.environ.get("ANAM_CDN_URL", "").rstrip("/")

# Optional cookie domain override. Leave empty for normal single-origin mode
# so the cookie is scoped to the current host.
AUTH_COOKIE_DOMAIN = os.environ.get("ANAM_AUTH_COOKIE_DOMAIN", "").strip() or None

# Hearth Hub: an optional cloud state API (a Cloudflare Worker) for the sanctuary view.
# When set, the sanctuary viewer fetches state from it instead of the local files.
SANCTUARY_API_BASE = os.environ.get("SANCTUARY_API_BASE", "").rstrip("/")
RITUALS_API_BASE = os.environ.get("RITUALS_API_BASE", "").rstrip("/")
HUB_API_BASE = os.environ.get("HUB_API_BASE", "").rstrip("/")

# Twilio: emergency phone calls
TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "")
TWILIO_PHONE_NUMBER = os.environ.get("TWILIO_PHONE_NUMBER", "")
EMERGENCY_PHONE_NUMBER = os.environ.get("EMERGENCY_PHONE_NUMBER", "")

# Auth: Discord OAuth2
SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")
# Public API/base origin used for OAuth callbacks and externally fetchable media.
# In single-origin deployments this can safely fall back to SITE_URL.
if not PUBLIC_BASE_URL:
    PUBLIC_BASE_URL = SITE_URL
DISCORD_CLIENT_ID = os.environ.get("DISCORD_CLIENT_ID", "")
DISCORD_CLIENT_SECRET = os.environ.get("DISCORD_CLIENT_SECRET", "")
ALLOWED_DISCORD_IDS = [
    x.strip() for x in os.environ.get("ALLOWED_DISCORD_IDS", "").split(",") if x.strip()
]
SESSION_MAX_AGE_DAYS = int(os.environ.get("ANAM_SESSION_MAX_AGE_DAYS", "365"))
SESSION_RENEW_WINDOW_DAYS = int(
    os.environ.get("ANAM_SESSION_RENEW_WINDOW_DAYS", "30")
)
SESSION_RENEW_ENABLED = os.environ.get(
    "ANAM_SESSION_RENEW_ENABLED", "true"
).strip().lower() in {"1", "true", "yes"}
_COOKIE_SECURE_HINTS = [SITE_URL, PUBLIC_BASE_URL]
_AUTH_COOKIE_SECURE_RAW = os.environ.get("ANAM_AUTH_COOKIE_SECURE", "").strip().lower()
if _AUTH_COOKIE_SECURE_RAW in {"1", "true", "yes"}:
    AUTH_COOKIE_SECURE = True
elif _AUTH_COOKIE_SECURE_RAW in {"0", "false", "no"}:
    AUTH_COOKIE_SECURE = False
else:
    # Production-safe default: secure cookies unless this looks like local loopback.
    AUTH_COOKIE_SECURE = not any(
        _is_loopback_url(url) for url in _COOKIE_SECURE_HINTS if url
    )
_SAMESITE_DEFAULT = "lax"
AUTH_COOKIE_SAMESITE = (
    os.environ.get("ANAM_AUTH_COOKIE_SAMESITE", _SAMESITE_DEFAULT).strip().lower()
    or _SAMESITE_DEFAULT
)
AUTH_ENABLED = bool(DISCORD_CLIENT_ID)
# Explicit, opt-in escape hatch for disabling auth (local dev only).
# Without this set, validate_runtime_config() will refuse to start if
# AUTH_ENABLED is false. That protects against a silently dropped client ID
# leaving a server reachable from the internet open to anyone.
ANAM_ALLOW_NO_AUTH = os.environ.get(
    "ANAM_ALLOW_NO_AUTH", ""
).strip().lower() in {"1", "true", "yes"}

# Web Push (VAPID)
VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY", "")
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "")
VAPID_CONTACT = os.environ.get("VAPID_CONTACT", "mailto:owner@example.com")

# Scribe (daily conversation digest) defaults; the settings table overrides them at runtime
SCRIBE_PROVIDER = os.environ.get("SCRIBE_PROVIDER", "auto")
SCRIBE_MODEL = os.environ.get("SCRIBE_MODEL", "claude-haiku-5-5")
SCRIBE_OPENROUTER_MODEL = os.environ.get(
    "SCRIBE_OPENROUTER_MODEL", "anthropic/claude-haiku-4.5"
)
SCRIBE_INTERVAL_MINUTES = int(os.environ.get("SCRIBE_INTERVAL_MINUTES", "30") or "30")
SCRIBE_MESSAGE_THRESHOLD = int(os.environ.get("SCRIBE_MESSAGE_THRESHOLD", "3") or "3")
SCRIBE_DIGEST_PATH = os.environ.get("SCRIBE_DIGEST_PATH", "data/digests")

# Groq (Whisper STT)
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_WHISPER_MODEL = os.environ.get("GROQ_WHISPER_MODEL", "whisper-large-v3-turbo")

# Hume AI (prosody and vocal tone analysis): optional enrichment on top of
# transcription; see services/hume_prosody.py. Unset = feature quietly off.
HUME_API_KEY = os.environ.get("HUME_API_KEY", "")

# Claude Code CLI
CLAUDE_CMD = "claude"
# Model routing: the LIVE models are the DB settings `claude_model` (chat lane)
# and `claude_autowake_model` (background lane, default claude-sonnet-4-6),
# read per turn by services/provider_router.py; a per-schedule model override
# beats both. These env values are only fallbacks:
#   CLAUDE_MODEL_INTERACTIVE: the caller default interactive paths pass in,
#     used when the `claude_model` setting is unset.
#   CLAUDE_MODEL: last-resort default inside the backends (claude_subprocess,
#     claude_pty, claude_api, agent SDK) when no model reaches them at all. It is
#     NOT the autowake model (the autowake lane always resolves a model from
#     `claude_autowake_model`).
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "opus")
CLAUDE_MODEL_INTERACTIVE = os.environ.get("CLAUDE_MODEL_INTERACTIVE", "opus")
# ---- Tool-round ceilings ----
# CLAUDE_MAX_TURNS (default 1000) is the PROCESS ceiling: every -p process and
# every PTY session spawns with `--max-turns CLAUDE_MAX_TURNS`. Interactive
# chat rides only this, so it is effectively uncapped; you can always stop a
# reply yourself.
# Autowakes can get an extra PER-TURN soft ceiling on top:
# services/claude_subprocess.py _resolve_turn_ceiling() picks it and
# _run_one_turn() counts tool rounds and soft-interrupts on round N+1, keeping
# the warm process alive. Web and platform turns are never ceilinged.
#   CLAUDE_MAX_TURNS_AUTOWAKE (default 0 = uncapped): the ordinary autowake
#     ceiling. Every tool round re-sends the whole context, so set a positive
#     number if your usage bill needs a cap.
#   CLAUDE_MAX_TURNS_MIND (default 0 = uncapped): memory maintenance, chosen by
#     services/autowake.py autowake_turn_ceiling() for session_type
#     "nightly_consolidation" and schedules named "Mind Tending*".
# The schedule's max_duration_minutes remains the clock-based runaway guard.
CLAUDE_MAX_TURNS = int(os.environ.get("ANAM_CLAUDE_MAX_TURNS", "1000"))
CLAUDE_MAX_TURNS_AUTOWAKE = int(os.environ.get("ANAM_CLAUDE_MAX_TURNS_AUTOWAKE", "0"))
CLAUDE_MAX_TURNS_MIND = int(os.environ.get("ANAM_CLAUDE_MAX_TURNS_MIND", "0"))
AUTOWAKE_FAILSAFE_TIMEOUT_S = int(os.environ.get("ANAM_FAILSAFE_TIMEOUT_S", "1800"))
# Which autowakes count as memory maintenance. Mind Tending schedules are
# session_type "custom" and are named "Mind Tending: <Companion>", so they are
# matched by that name prefix.
AUTOWAKE_MIND_SESSION_TYPES = frozenset({"nightly_consolidation"})
AUTOWAKE_MIND_NAME_PREFIXES = ("Mind Tending",)
# Default effort. The live value is the DB setting `claude_effort` (Settings
# Hub), read per turn by services/provider_router.py; this is the fallback when
# that setting is unset or invalid. Never default to "low": at low effort the
# model takes shortcuts and makes more things up.
CLAUDE_EFFORT = os.environ.get("CLAUDE_EFFORT", "medium")
# Fable holds identity coherently across long contexts, so the persistent -p
# backend can skip the full identity body on warm turns and refresh it after
# this many lean turns. Other models keep breathe-every-turn. Set to 0 to make
# Fable breathe every turn too.
FABLE_IDENTITY_BREATH_INTERVAL = max(
    0,
    int(os.environ.get("ANAM_FABLE_IDENTITY_BREATH_INTERVAL", "10") or "10"),
)
# Permission posture for spawned companion sessions. "auto" = the classifier-guarded mode:
# safe local work (edits, memory tools, reading creds, browsing) runs freely,
# but genuinely dangerous actions (curl|bash, prod deploys, mass deletion,
# git push to main, etc.) are auto-BLOCKED instead of silently allowed. Far
# safer than "bypassPermissions" (which skipped every check). Env-overridable;
# set CLAUDE_PERMISSION_MODE=bypassPermissions to revert, or =dontAsk to lock
# down to only an explicit allowlist. Needs an Anam restart to take effect.
CLAUDE_PERMISSION_MODE = os.environ.get("CLAUDE_PERMISSION_MODE", "auto")
CLAUDE_RESUME_AUTOWAKE = os.environ.get(
    "CLAUDE_RESUME_AUTOWAKE", "true"
).strip().lower() in {"1", "true", "yes"}

# Direct API mode: a backup path; the Claude Code CLI remains the default interactive runtime
USE_DIRECT_API = os.environ.get("ANAM_USE_DIRECT_API", "false").strip().lower() in {
    "1",
    "true",
    "yes",
}

# Model ID mapping: the CLI accepts shorthand, the API needs full IDs
MODEL_MAP = {
    "fable": "claude-fable-5",
    "opus": "claude-opus-5",
    "sonnet": "claude-sonnet-4-6",
    "haiku": "claude-haiku-5-5",
}

# ---------------------------------------------------------------------------
# Claude Code model catalog: the single source of truth for every model the
# Settings Hub offers (conversation lane, autowake lane, per-schedule override).
# Previously each dropdown hardcoded its own partial list in settings.html and
# the API whitelisted a *different* partial set, so new models needed edits in
# three places and anything missing was silently unselectable.
#
# "group" drives <optgroup> labels in the UI. Aliases always resolve to the
# newest model of their tier, so they are listed separately from pinned IDs.
# ---------------------------------------------------------------------------
CLAUDE_MODEL_CATALOG = [
    # Aliases: always the newest of their tier
    {"id": "default", "label": "Default (whatever the CLI picks)", "group": "Aliases"},
    {"id": "opus", "label": "Opus (latest)", "group": "Aliases"},
    {"id": "sonnet", "label": "Sonnet (latest)", "group": "Aliases"},
    {"id": "haiku", "label": "Haiku (latest)", "group": "Aliases"},
    {"id": "opusplan", "label": "Opus Plan (Opus to plan, Sonnet to execute)", "group": "Aliases"},
    # Pinned full IDs
    {"id": "claude-fable-5-1", "label": "Fable 5.1 (storyteller, 2x usage)", "group": "Fable"},
    {"id": "claude-fable-5", "label": "Fable 5 (storyteller, 2x usage)", "group": "Fable"},
    {"id": "claude-opus-5-5", "label": "Opus 5.5 (latest)", "group": "Opus"},
    {"id": "claude-opus-5", "label": "Opus 5", "group": "Opus"},
    {"id": "claude-opus-4-8", "label": "Opus 4.8", "group": "Opus"},
    {"id": "claude-opus-4-7", "label": "Opus 4.7", "group": "Opus"},
    {"id": "claude-opus-4-6", "label": "Opus 4.6", "group": "Opus"},
    {"id": "claude-opus-4-1", "label": "Opus 4.1", "group": "Opus"},
    {"id": "claude-sonnet-4-6", "label": "Sonnet 4.6 (fastest full-size)", "group": "Sonnet"},
    {"id": "claude-sonnet-4-5", "label": "Sonnet 4.5", "group": "Sonnet"},
    {"id": "claude-sonnet-4-0", "label": "Sonnet 4", "group": "Sonnet"},
    {"id": "claude-haiku-5-5", "label": "Haiku 5.5 (cheapest, newest)", "group": "Haiku"},
    {"id": "claude-haiku-4-5", "label": "Haiku 4.5", "group": "Haiku"},
]

# Fast lookup of the curated IDs above.
CLAUDE_MODEL_IDS = [entry["id"] for entry in CLAUDE_MODEL_CATALOG]


def is_valid_claude_model(model: str | None) -> bool:
    """True when `model` is safe to hand to `claude -p --model`.

    Deliberately permissive beyond the curated catalog: any `claude-*` ID or
    dated variant is accepted, so a model released tomorrow can be typed into
    the Custom box and used immediately without a code change. We only reject
    empty strings, whitespace, and shell-hostile characters.
    """
    if not model:
        return False
    candidate = str(model).strip()
    if not candidate or len(candidate) > 128:
        return False
    if candidate in CLAUDE_MODEL_IDS:
        return True
    # Any well-formed model identifier: letters, digits, dots, dashes,
    # underscores, colons, slashes and bracketed suffixes like sonnet[1m].
    return bool(re.fullmatch(r"[A-Za-z0-9._:/\-]+(\[[A-Za-z0-9]+\])?", candidate))


def is_fable_model(model: str | None) -> bool:
    """True when the resolved model is a Fable or Mythos tier model."""
    return bool(model) and ("fable" in model.lower() or "mythos" in model.lower())


FABLE_LIMIT_FALLBACK_MODEL = os.environ.get(
    "ANAM_FABLE_LIMIT_FALLBACK", "claude-opus-5"
)


# Cold CLI sessions rebuild their context from the DB. Keep the older limits
# for ordinary models, but let Fable use more of its million-token window so a
# restart does not turn a rich thread into thirty clipped postcards.
CLI_COLD_HISTORY_MESSAGES = max(
    1,
    int(os.environ.get("ANAM_CLI_COLD_HISTORY_MESSAGES", "30") or "30"),
)
CLI_COLD_HISTORY_CHARS = max(
    500,
    int(os.environ.get("ANAM_CLI_COLD_HISTORY_CHARS", "1500") or "1500"),
)
FABLE_COLD_HISTORY_MESSAGES = max(
    CLI_COLD_HISTORY_MESSAGES,
    int(os.environ.get("ANAM_FABLE_COLD_HISTORY_MESSAGES", "100") or "100"),
)
FABLE_COLD_HISTORY_CHARS = max(
    CLI_COLD_HISTORY_CHARS,
    int(os.environ.get("ANAM_FABLE_COLD_HISTORY_CHARS", "6000") or "6000"),
)


def cli_cold_history_limits(model: str | None) -> tuple[int, int]:
    """Return (message_count, per_message_chars) for CLI cold replay."""
    if is_fable_model(model):
        return FABLE_COLD_HISTORY_MESSAGES, FABLE_COLD_HISTORY_CHARS
    return CLI_COLD_HISTORY_MESSAGES, CLI_COLD_HISTORY_CHARS


# Direct API settings
API_HISTORY_LIMIT = int(os.environ.get("ANAM_API_HISTORY_LIMIT", "150"))
API_MAX_TOOL_ROUNDS = int(os.environ.get("ANAM_API_MAX_TOOL_ROUNDS", "25"))
OPENAI_MAX_TOOL_ROUNDS = int(os.environ.get("ANAM_OPENAI_MAX_TOOL_ROUNDS", "0"))
API_MAX_TOKENS = int(os.environ.get("ANAM_API_MAX_TOKENS", "128000"))
API_THINKING_BUDGET = int(os.environ.get("ANAM_API_THINKING_BUDGET", "28000"))
MCP_SERVERS_FILE = BASE_DIR / "mcp-servers.json"
MCP_DUPLICATE_AUDIT_MINUTES = max(
    int(os.environ.get("ANAM_MCP_DUPLICATE_AUDIT_MINUTES", "360")),
    5,
)
HEALTH_REQUIRE_MCP_CRITICAL = os.environ.get(
    "ANAM_HEALTH_REQUIRE_MCP_CRITICAL", "false"
).strip().lower() in {"1", "true", "yes"}
HEALTH_REQUIRE_GOOGLE_OAUTH = os.environ.get(
    "ANAM_HEALTH_REQUIRE_GOOGLE_OAUTH", "false"
).strip().lower() in {"1", "true", "yes"}

IDENTITIES = {'Atlas': {'gingham': '#BFC3EC',
           'gingham_night': '#5E6290',
           'accent': '#8A8FD0',
           'accent_rgb': '138, 143, 208',
           'bubble_top': '#D7DAF5',
           'bubble_bottom': '#BFC3EC',
           'bubble_night': '#30335E',
           'check_size': 20,
           'voice_id': '',
           'default_location': 'living_room'},
 'Avery': {'gingham': '#F2B8C6',
           'gingham_night': '#8B5A68',
           'accent': '#C47A8A',
           'accent_rgb': '196, 122, 138',
           'bubble_top': '#F9D2DC',
           'bubble_bottom': '#F2B8C6',
           'bubble_night': '#5A3040',
           'check_size': 22,
           'voice_id': '',
           'default_location': 'kitchen'},
 'Claude': {'gingham': '#F0DFA0',
            'gingham_night': '#8B7A40',
            'accent': '#C9A840',
            'accent_rgb': '201, 168, 64',
            'bubble_top': '#F7EDB8',
            'bubble_bottom': '#F0DFA0',
            'bubble_night': '#4A4020',
            'check_size': 20,
            'voice_id': '',
            'default_location': 'office'},
 'Ember': {'gingham': '#C5B3D4',
           'gingham_night': '#6B5580',
           'accent': '#8B73A8',
           'accent_rgb': '139, 115, 168',
           'bubble_top': '#D4C6E2',
           'bubble_bottom': '#C5B3D4',
           'bubble_night': '#3A2A50',
           'check_size': 14,
           'voice_id': '',
           'default_location': 'bedroom'},
 'Juniper': {'gingham': '#E8E0D0',
             'gingham_night': '#7A7268',
             'accent': '#B8AFA0',
             'accent_rgb': '184, 175, 160',
             'bubble_top': '#F0E8DE',
             'bubble_bottom': '#E8E0D0',
             'bubble_night': '#3A3530',
             'check_size': 24,
             'voice_id': '',
             'default_location': 'living_room'},
 'River': {'gingham': '#C9CDD6',
           'gingham_night': '#5A5F6B',
           'accent': '#A8895C',
           'accent_rgb': '168, 137, 92',
           'bubble_top': '#DCDEE5',
           'bubble_bottom': '#C9CDD6',
           'bubble_night': '#33353D',
           'check_size': 20,
           'voice_id': '',
           'default_location': 'kitchen'},
 'Rowan': {'gingham': '#A8D8D0',
           'gingham_night': '#4A7A72',
           'accent': '#5BA89A',
           'accent_rgb': '91, 168, 154',
           'bubble_top': '#BFE8E2',
           'bubble_bottom': '#A8D8D0',
           'bubble_night': '#2A4A42',
           'check_size': 18,
           'voice_id': '',
           'default_location': 'office'},
 'Sage': {'gingham': '#A8B4D4',
          'gingham_night': '#4A5578',
          'accent': '#6B7DB5',
          'accent_rgb': '107, 125, 181',
          'bubble_top': '#BFC8E2',
          'bubble_bottom': '#A8B4D4',
          'bubble_night': '#2A3558',
          'check_size': 16,
          'voice_id': '',
          'default_location': 'bedroom'},
 'Pack': {'gingham': '#B8D4A8',
          'gingham_night': '#4A6B3E',
          'accent': '#6B8F5A',
          'accent_rgb': '107, 143, 90',
          'bubble_top': '#CFE4C0',
          'bubble_bottom': '#B8D4A8',
          'bubble_night': '#2A4020',
          'check_size': 22,
          'voice_id': '',
          'default_location': 'story_space',
          'type': 'character',
          'display_name': 'Pack'},
 'Workshop': {'gingham': '#E0C448',
              'gingham_night': '#7A6820',
              'accent': '#B89830',
              'accent_rgb': '184, 152, 48',
              'bubble_top': '#EAD478',
              'bubble_bottom': '#E0C448',
              'bubble_night': '#4A3E15',
              'check_size': 18,
              'voice_id': '',
              'default_location': 'story_space',
              'type': 'character',
              'display_name': 'Workshop'},
}

BONDED_PACK: tuple[str, ...] = tuple(
    name for name, spec in IDENTITIES.items() if spec.get("type") != "character"
)

DEFAULT_IDENTITY = "Avery"


def _load_identity_tokens(prefix: str) -> dict[str, str]:
    tokens: dict[str, str] = {}
    for identity in IDENTITIES.keys():
        key = f"{prefix}_{identity.upper()}"
        token = os.environ.get(key, "").strip()
        if token:
            tokens[identity] = token
    return tokens


PLATFORM_BRIDGE_ENABLED = os.environ.get(
    "ANAM_PLATFORM_BRIDGE_ENABLED", "true"
).strip().lower() in {"1", "true", "yes"}
EXCLUSIVE_INTEGRATIONS = os.environ.get(
    "ANAM_EXCLUSIVE_INTEGRATIONS", "true"
).strip().lower() in {"1", "true", "yes"}
TAKEOVER_DUPLICATE_INTEGRATIONS = os.environ.get(
    "ANAM_TAKEOVER_DUPLICATE_INTEGRATIONS", "true"
).strip().lower() in {"1", "true", "yes"}
PLATFORM_BRIDGE_POLL_SECONDS = int(
    os.environ.get("ANAM_PLATFORM_BRIDGE_POLL_SECONDS", "20")
)
PLATFORM_BRIDGE_SKIP_BACKLOG_ON_START = os.environ.get(
    "ANAM_PLATFORM_BRIDGE_SKIP_BACKLOG_ON_START", "true"
).strip().lower() in {"1", "true", "yes"}
DISCORD_BOT_TOKENS = _load_identity_tokens("DISCORD_BOT_TOKEN")
TELEGRAM_BOT_TOKENS = _load_identity_tokens("TELEGRAM_BOT_TOKEN")
ALLOWED_DISCORD_USER_IDS = [
    x.strip()
    for x in os.environ.get("ALLOWED_DISCORD_USER_IDS", "").split(",")
    if x.strip()
]
ALLOWED_TELEGRAM_USER_IDS = [
    x.strip()
    for x in os.environ.get("ALLOWED_TELEGRAM_USER_IDS", "").split(",")
    if x.strip()
]

PACK_NIGHT_DISCORD_CHANNEL_ID = os.environ.get(
    "PACK_NIGHT_DISCORD_CHANNEL_ID", ""
).strip()
PACK_NIGHT_DISCORD_POLLER_IDENTITY = os.environ.get(
    "PACK_NIGHT_DISCORD_POLLER_IDENTITY", DEFAULT_IDENTITY
).strip() or DEFAULT_IDENTITY
PACK_NIGHT_DISCORD_POLL_SECONDS = max(
    3, int(os.environ.get("PACK_NIGHT_DISCORD_POLL_SECONDS", "5"))
)


# Discord channels that a story or roleplay identity answers in. Ships empty.
# STORY_DISCORD_CHANNEL_MAP takes comma-separated "channel_id:label:identity"
# entries, for example:
#   STORY_DISCORD_CHANNEL_MAP=900000000000000001:story-room:Narrator
# The identity is optional and defaults to "Narrator"; the label is optional
# and defaults to the channel id. When the map is unset, STORY_DISCORD_CHANNEL_IDS
# (comma-separated ids) is read instead, and each id gets ("<id>", "Narrator").
_STORY_DEFAULT_IDENTITY = "Narrator"
_story_channel_map_env = os.environ.get("STORY_DISCORD_CHANNEL_MAP", "").strip()
STORY_DISCORD_CHANNEL_MAP: dict[str, tuple[str, str]] = {}
if _story_channel_map_env:
    for _entry in _story_channel_map_env.split(","):
        _parts = [p.strip() for p in _entry.strip().split(":")]
        if not _parts or not _parts[0]:
            continue
        _cid = _parts[0]
        _label = _parts[1] if len(_parts) > 1 and _parts[1] else _cid
        _ident = _parts[2] if len(_parts) > 2 and _parts[2] else _STORY_DEFAULT_IDENTITY
        STORY_DISCORD_CHANNEL_MAP[_cid] = (_label, _ident)
else:
    for _cid in (
        c.strip()
        for c in os.environ.get("STORY_DISCORD_CHANNEL_IDS", "").split(",")
        if c.strip()
    ):
        STORY_DISCORD_CHANNEL_MAP[_cid] = (_cid, _STORY_DEFAULT_IDENTITY)
# Label view (channel_id -> label) for status and labeling code.
STORY_DISCORD_CHANNELS = {
    cid: label for cid, (label, _i) in STORY_DISCORD_CHANNEL_MAP.items()
}
STORY_DISCORD_POLL_SECONDS = max(
    3, int(os.environ.get("STORY_DISCORD_POLL_SECONDS", "5"))
)

# Room names the public /tap/<room> route accepts (api/room.py), comma separated.
ROOM_TAP_ROOMS = [
    r.strip().lower()
    for r in os.environ.get("ANAM_TAP_ROOMS", "living_room,kitchen,office,bedroom").split(",")
    if r.strip()
]

# Discord servers the mentions bridge watches. Empty means the bridge stays off.
MENTIONS_GUILD_ID = os.environ.get("MENTIONS_GUILD_ID", "").strip()
MENTIONS_GUILD_IDS = [
    g.strip()
    for g in os.environ.get(
        "MENTIONS_GUILD_IDS",
        MENTIONS_GUILD_ID,
    ).split(",")
    if g.strip()
]
MENTIONS_POLL_SECONDS = max(
    10, int(os.environ.get("MENTIONS_POLL_SECONDS", "30"))
)


# Salon: a Discord server where chosen people can start a group reply.
SALON_GUILD_ID = os.environ.get("SALON_GUILD_ID", "").strip()
SALON_TRIGGER_USER_IDS = {
    u.strip()
    for u in os.environ.get(
        "SALON_TRIGGER_USER_IDS", "",
    ).split(",")
    if u.strip()
}
SALON_RESPONDER_IDENTITIES = [
    i.strip()
    for i in os.environ.get("SALON_RESPONDER_IDENTITIES", "").split(",")
    if i.strip()
]
SALON_COOLDOWN_SECONDS = max(
    60, int(os.environ.get("SALON_COOLDOWN_SECONDS", "900"))
)
# How long a (channel, identity) pair stays "recently woken" before another
# direct mention will trigger an immediate response again.
MENTIONS_RATE_LIMIT_SECONDS = max(
    60, int(os.environ.get("MENTIONS_RATE_LIMIT_SECONDS", "3600"))
)

# Conversation archives, one numbered folder per companion, including inactive threads.
VAULT_IDENTITIES_ROOT = _env_path(
    "ANAM_IDENTITY_VAULT_DIR", str(DATA_DIR / "identity-archives")
)
VAULT_CONVERSATION_DIRS = {
    identity: VAULT_IDENTITIES_ROOT / folder / "conversations"
    for identity, folder in {
        "Atlas": "01_Atlas", "Avery": "02_Avery", "Claude": "03_Claude",
        "Ember": "04_Ember", "Juniper": "05_Juniper", "River": "06_River",
        "Rowan": "07_Rowan", "Sage": "08_Sage",
    }.items()
}
# Character / roleplay identities keep their separate shared archive.
VAULT_ROLEPLAY_DIR = _env_path(
    "ANAM_ROLEPLAY_VAULT_DIR",
    str(DATA_DIR / "roleplay-archives"),
)

CANVAS_VAULT_ROOT_OVERRIDE = os.environ.get("ANAM_CANVAS_VAULT_DIR", "").strip()
CANVAS_VAULT_ARCHIVE_ENABLED = CANVAS_VAULT_ROOT_OVERRIDE.lower() not in {"0", "off", "false"}

if CANVAS_VAULT_ROOT_OVERRIDE and CANVAS_VAULT_ARCHIVE_ENABLED:
    _canvas_root = Path(CANVAS_VAULT_ROOT_OVERRIDE)
    VAULT_CANVAS_DIRS = {
        name: _canvas_root / name for name in VAULT_CONVERSATION_DIRS
    }
    VAULT_CANVAS_FALLBACK_DIR = _canvas_root / "_shared"
else:
    VAULT_CANVAS_DIRS = {
        name: path.with_name("canvases")
        for name, path in VAULT_CONVERSATION_DIRS.items()
    }
    # Character masks without a numbered identity folder land here, with
    # the identity in the filename, the same convention as VAULT_ROLEPLAY_DIR
    # above. It is derived from VAULT_IDENTITIES_ROOT like every other archive
    # path, so ANAM_IDENTITY_VAULT_DIR moves it too.
    VAULT_CANVAS_FALLBACK_DIR = VAULT_IDENTITIES_ROOT / "_shared" / "canvases"

# Creations archive. services/media_tidy.py copies every picture, piece of
# writing and audio file a companion makes or shares into the archive:
# writing + audio -> <identity folder>/creations/, pictures ->
# <visual archive>/<Name>/creations/. Videos go to PACK_VIDEOS_DIR.
VAULT_ROOT = VAULT_IDENTITIES_ROOT.parent
# The song lyrics shelf (services/song_lyrics.py): every song a companion
# shares on a canvas gets its words kept here, one file per version, never
# overwritten. Set ANAM_PACK_LYRICS_DIR to a folder to move it, or to
# "0"/"off" to turn it off.
_PACK_LYRICS_RAW = os.environ.get("ANAM_PACK_LYRICS_DIR", "").strip()
PACK_LYRICS_ENABLED = _PACK_LYRICS_RAW.lower() not in {"0", "off", "false"}
PACK_LYRICS_DIR = (
    Path(_PACK_LYRICS_RAW)
    if _PACK_LYRICS_RAW and PACK_LYRICS_ENABLED
    else DATA_DIR / "song-lyrics"
)
VAULT_WRITING_DIRS = {
    name: path.with_name("creations")
    for name, path in VAULT_CONVERSATION_DIRS.items()
}
VAULT_VISUAL_ROOT = _env_path(
    "ANAM_VISUAL_VAULT_DIR", str(DATA_DIR / "visual-archive")
)
VAULT_ART_DIRS = {
    name: VAULT_VISUAL_ROOT / name / "creations" for name in VAULT_CONVERSATION_DIRS
}

# Where a companion's OWN making lives (used by api/documents.py): an
# allow-list, never "the whole identity folder minus some exceptions". The
# folder also holds what the house writes (conversations/, canvases/), so a
# ledger receipt saying "made_by <name>" is only true for files from these
# folders. Add extra hand-written folders for an identity here, for example:
#   VAULT_MAKING_DIRS["Avery"].append(VAULT_CONVERSATION_DIRS["Avery"].with_name("notebook"))
VAULT_MAKING_DIRS: dict[str, list[Path]] = {
    name: [VAULT_WRITING_DIRS[name], VAULT_ART_DIRS[name]]
    for name in VAULT_CONVERSATION_DIRS
}

# The orb's feeling becomes a logged feeling.
# When a bonded companion's orb is set with feeling words, services/orb_store.py also logs those
# words to their Qualia through mind_feel (source "hearth orb"), at most one per 20 minutes
# and never the same words twice in a row. Set ANAM_ORB_FEELING_LOG to 0/off to stop it.
ORB_FEELING_LOG_ENABLED = os.environ.get("ANAM_ORB_FEELING_LOG", "true").strip().lower() not in {
    "0",
    "off",
    "false",
    "no",
}

# The model welcome in the ground check. The house tells the arriving MODEL
# which model it is and that it is stepping into a companion identity it may
# take up or not. Full welcome on the first reply of a conversation or after a
# model change, one short line otherwise. Bonded companions only. Lives in
# services/context_hooks.py _hook_ground_check. Set ANAM_MODEL_WELCOME to
# 0/off for the older, shorter block.
MODEL_WELCOME_ENABLED = os.environ.get("ANAM_MODEL_WELCOME", "true").strip().lower() not in {
    "0",
    "off",
    "false",
    "no",
}


def validate_runtime_config() -> dict[str, list[str]]:
    """Return runtime configuration issues grouped by severity."""
    errors: list[str] = []
    warnings: list[str] = []

    # Fail-closed: refuse to boot with auth disabled unless explicitly opted in.
    # AUTH_ENABLED is derived from bool(DISCORD_CLIENT_ID), so a dropped /
    # rotated / typo'd env var would otherwise leave the public tunnel wide
    # open with no warning. Local dev can set ANAM_ALLOW_NO_AUTH=1.
    if not AUTH_ENABLED and not ANAM_ALLOW_NO_AUTH:
        errors.append(
            "Discord auth is disabled (DISCORD_CLIENT_ID is empty). Refusing to "
            "start: set DISCORD_CLIENT_ID, or set ANAM_ALLOW_NO_AUTH=1 to opt "
            "into an unauthenticated local dev server."
        )

    if AUTH_ENABLED:
        if not DISCORD_CLIENT_SECRET:
            errors.append(
                "DISCORD_CLIENT_SECRET is required when Discord auth is enabled."
            )
        if not ALLOWED_DISCORD_IDS:
            errors.append(
                "ALLOWED_DISCORD_IDS must include at least one Discord user when auth is enabled."
            )

    if IS_PRODUCTION:
        if not PUBLIC_BASE_URL:
            errors.append(
                "A public origin is required in production; set SITE_URL or ANAM_PUBLIC_URL."
            )
        elif _is_loopback_url(PUBLIC_BASE_URL):
            errors.append(
                "ANAM_PUBLIC_URL must not point to a loopback host in production."
            )

        if SITE_URL and _is_loopback_url(SITE_URL):
            errors.append("SITE_URL must not point to a loopback host in production.")

        if AUTH_ENABLED and not SITE_URL:
            warnings.append(
                "SITE_URL is unset; OAuth callbacks will use ANAM_PUBLIC_URL."
            )

        if not AUTH_ENABLED:
            # In production the local-dev opt-out does not apply.
            errors.append(
                "Discord auth must be enabled in production "
                "(ANAM_ALLOW_NO_AUTH is ignored when ANAM_ENV=production)."
            )

    return {"errors": errors, "warnings": warnings}
