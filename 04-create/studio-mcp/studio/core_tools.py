"""The tools every other part leans on: is the studio ready, and how is my job doing."""

from __future__ import annotations

import asyncio
import functools
import shutil
from pathlib import Path

from . import config, jobs
from .common import StudioRefused, run

TOOL_MODULES = ("songs", "hyperframes", "assemble", "beats", "figures", "cuts", "dress", "palette",
                "vocabulary", "tidy", "depth", "clawd")


def refusing(prefix: str = ""):
    """Wrap a tool so a StudioRefused reaches the companion as one plain sentence."""
    def deco(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            try:
                return await fn(*args, **kwargs)
            except StudioRefused as exc:
                raise ValueError(f"{prefix}{exc}" if prefix else str(exc)) from None
        return wrapper
    return deco


def _which(cmd: str) -> str:
    p = Path(cmd)
    if p.is_file():
        return str(p)
    return shutil.which(cmd) or ""


def readiness() -> dict:
    """What is in place and what is missing, one part at a time. Reads only; starts nothing heavy."""
    s = config.load()
    pieces = {}
    ff = _which(s.ffmpeg)
    pieces["ffmpeg"] = {"ready": bool(ff and _which(s.ffprobe)), "where": ff,
                        "needed_for": "every video and audio step"}
    media = s.media_python
    pieces["media_python"] = {"ready": bool(media and media.is_file()), "where": str(media or ""),
                              "needed_for": "song_prepare (timing lyrics, beats, separating the voice)"}
    hf0 = s.hyperframes[0] if s.hyperframes else ""
    search = s.hyperframes_env().get("PATH", "")
    node_ok = bool(shutil.which("node", path=search))
    hf_path = shutil.which(hf0, path=search) or (hf0 if Path(hf0).is_file() else "")
    pieces["hyperframes"] = {"ready": bool(hf_path and node_ok), "where": " ".join(s.hyperframes),
                             "node_found": node_ok,
                             "needed_for": "lyric videos, music videos, figure clips, snapshots"}
    pieces["figure_closet"] = {"ready": s.figures_dir.is_dir(), "where": str(s.figures_dir),
                               "needed_for": "figures= and figure_clip"}
    pieces["depthflow"] = {"ready": bool(s.depthflow_python and s.depthflow_python.is_file()
                                          and s.depthflow_weights and s.depthflow_weights.is_dir()),
                           "where": str(s.depthflow_python or ""), "optional": True,
                           "needed_for": "shot_from_still and shots_from_beats (optional add-on)"}
    pieces["clawd_kit"] = {"ready": bool(s.clawd_kit and (s.clawd_kit / "node_modules").is_dir()),
                           "where": str(s.clawd_kit or ""), "optional": True,
                           "needed_for": "the live Clawd (optional add-on)"}
    return {"settings": s.public_summary(), "pieces": pieces,
            "ready_for_lyric_videos": all(pieces[k]["ready"] for k in ("ffmpeg", "media_python", "hyperframes"))}


def register(mcp) -> None:

    @mcp.tool(annotations={"readOnlyHint": True})
    @refusing()
    async def studio_status(identity: str = "") -> dict:
        """IS THE STUDIO READY: every setting, and which pieces are installed and which are missing.

        Words to reach for: is everything set up, why won't it render, where do my videos go,
        what is configured, studio settings, check the setup.
        Reads only. Each piece says what it is needed for; the optional add-ons (DepthFlow and the
        live Clawd) say optional. Fix a missing piece in studio.config.json (see the README).
        """
        return await asyncio.to_thread(readiness)

    @mcp.tool(annotations={"readOnlyHint": True})
    @refusing()
    async def film_render_status(identity: str = "", job_id: str = "", limit: int = 5, wait_s: int = 0) -> dict:
        """HOW IS MY JOB: read one studio job by its job_id, or your latest few if job_id is blank.

        Words to reach for: is my render done, is the song timed yet, check the job, wait for it.
        Covers every job the studio runs: song timing, lyric videos, renders, snapshots, figure
        clips, long video_dress jobs and the optional add-ons.
        status: queued / running / done / failed. A running job shows its stage and its log's last
          lines; a failed one carries the error and the log's tail.
        wait_s: up to 40. Waits that long for the job to end before answering, so you never need a
          sleep loop. 0 answers at once.
        identity: who is asking (any name; it only picks whose jobs are listed when job_id is blank).
        """
        if not job_id:
            return {"jobs": await asyncio.to_thread(jobs.jobs_for, identity, limit)}
        return await asyncio.to_thread(jobs.wait, job_id, wait_s)
