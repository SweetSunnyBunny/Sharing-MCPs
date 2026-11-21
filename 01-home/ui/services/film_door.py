"""The film door: a companion renders a Remotion film as a job the house holds, not their turn."""

# ANAM GUIDE: FILM DOOR (Remotion renders as house-held jobs)
# What: start() checks a render request, writes data/films/jobs/<job_id>/job.json and
#   launches THIS module as a detached runner (python -m services.film_door <job_id>).
#   The runner renders with `npx remotion render` in data/films/remotion-studio on its
#   own clock (RENDER_LIMIT_S), then writes the film's receipt through
#   studio_ledger.append_made (road "remotion"), then arms a timer that wakes the maker
#   to LOOK at the frames before anyone is handed the film. status()/jobs_for() read back.
#   probe() is the same door for a LOOK: a handful of single frames as PNGs (law 7).
# Why: a film rendered from a bare shell rides the maker's turn, so a turn's failsafe
#   timer can cut a long render off partway. Films also need a receipt, or two cuts of
#   the same film sit side by side and nobody can say which one was handed over.
#   Copying to the media folder is already handled: media_tidy copies data/films/*/out/
#   every 15 minutes, so this door does not copy anything.
# Called by: scripts/anam_context_mcp.py (film_render_start, film_still_probe, film_render_status),
#   through the gateway, which stamps the bound identity.
# Tests: tests/test_film_door.py.
# Edit here when: the studio moves, the render command changes, or the wake wording does.
# Laws:
#   1. THE MAKER IS STAMPED, NEVER TYPED. A configured companion, or nothing starts.
#   2. NEVER OVERWRITE A FILM. An existing out file is refused; a revision is a new name
#      (give version="v2"), so every cut ever handed over survives.
#   3. CONTAINED. The composition id is a plain Remotion id; a props file must live inside
#      the studio. Nothing outside data/films is written.
#   4. THE RECEIPT IS ONLY WRITTEN FOR A REAL FILE. A failed or empty render writes no row.
#   5. THE WAKE IS BEST-EFFORT. If the timer can't be armed the job still records why,
#      so status() tells the maker the truth.
#   6. A DRAFT IS NOT A FINAL CUT. draft=True renders into out/drafts/, which media_tidy does not
#      sweep, so a half-size rough cut never lands in the media folder. Without this,
#      everything in out/, test clips included, would be shipped there.
#   7. A PROBE IS A LOOK, NOT A MADE THING. probe() renders single frames as PNGs inside the
#      job's own folder from ONE bundle (a still from an existing bundle is several times
#      faster than a cold one), writes no receipt, arms no wake, and deletes its bundle when it is done.
#   8. HYPERFRAMES COMES THROUGH THE SAME DOOR. studio=
#      "hyperframes" renders a PROJECT FOLDER directly inside data/films (hf-my-song,
#      hf-my-song-01...) with the hf.cmd launcher (HF_CMD), cwd = that project. Same laws: drafts go
#      to <project>/out/drafts/ (draft also asks HyperFrames for --quality=draft), finals to
#      <project>/out/, which media_tidy already sweeps, and nothing is overwritten. The
#      HyperFrames CLI's own default (renders/) is NOT swept, so renders left there never
#      reach the media folder. No scale and no props there (HyperFrames has neither):
#      concurrency maps to --workers, crf to --crf. Still probes stay Remotion-only for now.

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import BONDED_PACK, DATA_DIR

ROOT = Path(__file__).resolve().parents[1]
FILMS: Path = DATA_DIR / "films"
STUDIO: Path = DATA_DIR / "films" / "remotion-studio"
JOBS: Path = DATA_DIR / "films" / "jobs"
HF_CMD: Path = Path(os.getenv("ANAM_HF_CMD") or (Path.home() / "Tools" / "hf.cmd"))
STUDIOS = ("remotion", "hyperframes")
RENDER_LIMIT_S = 3 * 3600          # a full music video can take ~30 min; leave real room
PROBE_LIMIT_S = 15 * 60            # one bundle plus a handful of stills: minutes, not hours
MAX_PROBE_FRAMES = 8
WAKE_DELAY_S = 120                 # timers must be in the future; two minutes is plenty
LOG_TAIL_CHARS = 1500

_COMP_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,63}$")
_VERSION_RE = re.compile(r"^v\d{1,3}$")


class FilmRefused(ValueError):
    """Nothing was started. The message says why, plainly."""


def _stamp(identity: str) -> str:
    name = str(identity or "").strip()
    match = next((b for b in BONDED_PACK if b.lower() == name.lower()), "")
    if not match:
        raise FilmRefused("No companion to stamp, so no film was started." if not name
                          else f"'{name}' isn't a configured companion, so no film was started.")
    return match


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    return s[:60]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _job_file(job_id: str) -> Path:
    if not re.fullmatch(r"[a-z]+-\d{14}-[0-9a-f]{4}", str(job_id or "")):
        raise FilmRefused(f"'{job_id}' isn't a film job id.")
    return JOBS / job_id / "job.json"


def _write_job(job: dict) -> None:
    # Each writer gets its own tmp name, and Windows gets a few tries at the swap:
    # os.replace there refuses while another process (a status read) has job.json open.
    # (A shared "job.tmp" name let start() and the runner collide, and start's write
    # died with PermissionError.)
    path = JOBS / job["job_id"] / "job.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"job.{os.getpid()}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 19:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05 * (attempt + 1))


def _read_job(job_id: str) -> dict:
    path = _job_file(job_id)
    if not path.is_file():
        raise FilmRefused(f"No film job '{job_id}'.")
    return json.loads(path.read_text(encoding="utf-8"))


def _check_comp(composition: str) -> str:
    comp = str(composition or "").strip()
    if not _COMP_RE.fullmatch(comp):
        raise FilmRefused(f"'{comp}' isn't a Remotion composition id (letters, numbers, hyphens).")
    return comp


def _check_studio(studio: str) -> str:
    s = str(studio or "remotion").strip().lower()
    if s not in STUDIOS:
        raise FilmRefused(f"studio should be remotion or hyperframes, not '{studio}'.")
    return s


def _check_project(project: str) -> Path:
    """Law 8: a HyperFrames project is a folder directly inside data/films with its own index.html."""
    name = str(project or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise FilmRefused(f"'{name}' isn't a HyperFrames project folder name (letters, numbers, - _).")
    folder = FILMS / name
    if not (folder / "hyperframes.json").is_file() or not (folder / "index.html").is_file():
        raise FilmRefused(f"{name} isn't a HyperFrames project (no hyperframes.json and index.html in "
                          f"data/films/{name}).")
    return folder


def _check_props(props_path: str) -> str:
    if not str(props_path or "").strip():
        return ""
    p = Path(str(props_path).strip().strip('"'))
    if not p.is_absolute():
        p = STUDIO / p
    try:
        p.resolve().relative_to(STUDIO.resolve())
    except ValueError:
        raise FilmRefused("A props file has to live inside the remotion studio.") from None
    if not (p.is_file() and p.suffix.lower() == ".json"):
        raise FilmRefused(f"No props .json at {p}.")
    # npx is a .CMD on Windows, so its arguments pass through cmd.exe: keep the
    # part of the path the caller chose to plain characters.
    rel = p.resolve().relative_to(STUDIO.resolve())
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in rel.parts):
        raise FilmRefused("Name the props file and its folders with letters, numbers, - _ . only.")
    return str(p)


def _check_number(name: str, value, lo, hi, kind):
    """None or blank stays None (Remotion's own default); anything else must be in range."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise FilmRefused(f"{name} should be a number, not {value}.")
    try:
        n = kind(value)
    except (TypeError, ValueError):
        raise FilmRefused(f"{name} should be a number, not '{value}'.") from None
    if kind is int and float(value) != n:
        raise FilmRefused(f"{name} should be a whole number, not {value}.")
    if not (lo <= n <= hi):
        raise FilmRefused(f"{name} should be between {lo} and {hi}, not {value}.")
    return n


def _new_job_id(maker: str) -> tuple[str, datetime]:
    stamp = _now()
    return f"{maker.lower()}-{stamp.strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(2)}", stamp


def plan(identity: str, composition: str, title: str, *, made_for: str = "", version: str = "",
         out_name: str = "", draft: bool | None = None, props_path: str = "",
         scale: float | None = None, crf: int | None = None, concurrency: int | None = None,
         studio: str = "remotion") -> dict:
    """Check a render request and build its job record. No side effects.

    studio="hyperframes": `composition` names the project folder inside data/films (law 8).
    """
    maker = _stamp(identity)
    kind = _check_studio(studio)
    if kind == "hyperframes":
        home = _check_project(composition)
        comp = home.name
        if str(props_path or "").strip():
            raise FilmRefused("HyperFrames has no props file; its variables live in the project.")
        if scale not in (None, ""):
            raise FilmRefused("HyperFrames has no scale. Use draft=true for a quick rough cut.")
    else:
        home = STUDIO
        comp = _check_comp(composition)
    clean_title = " ".join(str(title or "").split())[:120]
    if not clean_title:
        raise FilmRefused("A film needs a title, so its revisions can find each other.")
    ver = str(version or "").strip().lower()
    if ver and not _VERSION_RE.fullmatch(ver):
        raise FilmRefused(f"version should look like v2, not '{version}'.")
    base = _slug(out_name) or _slug(clean_title) or _slug(comp)
    name = f"{base}_{ver}" if ver else base
    # Law 6: a draft renders where media_tidy can't see it.
    out = (home / "out" / "drafts" if draft is True else home / "out") / f"{name}.mp4"
    if out.exists():
        raise FilmRefused(f"{out.name} already exists, and the door never overwrites a film. "
                          f"Give it a version (v2, v3) or a new out_name.")
    props = _check_props(props_path) if kind == "remotion" else ""
    settings = {"scale": _check_number("scale", scale, 0.1, 1.0, float) if kind == "remotion" else None,
                "crf": _check_number("crf", crf, 1, 51, int),
                "concurrency": _check_number("concurrency", concurrency, 1, 16, int)}
    job_id, stamp = _new_job_id(maker)
    return {
        "job_id": job_id,
        "studio": kind,
        "project_dir": str(home),
        "made_by": maker,
        "made_for": str(made_for or "").strip()[:40],
        "composition": comp,
        "title": clean_title,
        "version": ver,
        "draft": draft if isinstance(draft, bool) else None,
        "props": props,
        "out": str(out),
        **settings,
        "status": "queued",
        "created_at": stamp.isoformat(timespec="seconds"),
        "limit_s": RENDER_LIMIT_S,
    }


def probe_plan(identity: str, composition: str, frames, *, props_path: str = "") -> dict:
    """Check a still-probe request and build its job record. No side effects."""
    maker = _stamp(identity)
    comp = _check_comp(composition)
    if isinstance(frames, (int, str)):
        frames = [frames]
    try:
        wanted = sorted({int(f) for f in (frames or []) if not isinstance(f, bool)})
    except (TypeError, ValueError):
        raise FilmRefused("frames should be whole frame numbers, like [0, 90, 312].") from None
    if not wanted:
        raise FilmRefused("Name at least one frame to look at.")
    if wanted[0] < 0:
        raise FilmRefused("Frame numbers start at 0.")
    if len(wanted) > MAX_PROBE_FRAMES:
        raise FilmRefused(f"A probe looks at {MAX_PROBE_FRAMES} frames at most; render a draft for more.")
    job_id, stamp = _new_job_id(maker)
    return {
        "job_id": job_id,
        "kind": "stills",
        "made_by": maker,
        "composition": comp,
        "title": f"{comp} stills",
        "frames": wanted,
        "props": _check_props(props_path),
        "out_dir": str(JOBS / job_id / "stills"),
        "status": "queued",
        "created_at": stamp.isoformat(timespec="seconds"),
        "limit_s": PROBE_LIMIT_S,
    }


def _spawn_runner(job_id: str, log: Path) -> int:
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    with open(log, "ab") as fh:
        proc = subprocess.Popen(
            [sys.executable, "-m", "services.film_door", job_id],
            cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT,
            creationflags=flags, close_fds=True,
        )
    return proc.pid


def _need_studio() -> None:
    if not (STUDIO / "package.json").is_file():
        raise FilmRefused(f"The remotion studio isn't at {STUDIO}.")


def _need_hyperframes() -> None:
    if not HF_CMD.is_file():
        raise FilmRefused(f"The HyperFrames launcher isn't at {HF_CMD}.")


def start(identity: str, composition: str, title: str, *, _spawn=None, **kwargs) -> dict:
    """Queue a render and hand it to a detached runner. Returns the job record at once."""
    if _check_studio(kwargs.get("studio")) == "hyperframes":
        _need_hyperframes()
    else:
        _need_studio()
    return _hand_off(plan(identity, composition, title, **kwargs), _spawn)


def probe(identity: str, composition: str, frames, *, props_path: str = "", _spawn=None) -> dict:
    """Queue a still probe (single frames as PNGs) on a detached runner. Returns at once."""
    _need_studio()
    return _hand_off(probe_plan(identity, composition, frames, props_path=props_path), _spawn)


def _hand_off(job: dict, _spawn=None) -> dict:
    log = JOBS / job["job_id"] / "render.log"
    job["log"] = str(log)
    _write_job(job)
    # From the spawn on, job.json belongs to the runner alone. Writing it again here
    # could roll its "rendering"/"done" back to "queued", so the pid goes beside it.
    pid = (_spawn or _spawn_runner)(job["job_id"], log)
    try:
        (JOBS / job["job_id"] / "runner.pid").write_text(str(pid), encoding="ascii")
    except OSError:
        pass
    return dict(job, runner_pid=pid)


def _tail(path: str) -> str:
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-LOG_TAIL_CHARS:]


def status(job_id: str) -> dict:
    job = _read_job(job_id)
    if job.get("status") in ("queued", "rendering") and job.get("log"):
        job["log_tail"] = _tail(job["log"])[-600:]
    return job


def jobs_for(identity: str, limit: int = 10) -> list[dict]:
    maker = _stamp(identity).lower()
    if not JOBS.is_dir():
        return []
    found = sorted((p for p in JOBS.glob(f"{maker}-*/job.json")), reverse=True)
    out = []
    for p in found[: max(1, min(int(limit or 10), 50))]:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def _render_cmd(job: dict) -> list[str]:
    if job.get("studio") == "hyperframes":
        # Law 8. hf.cmd pins the HyperFrames version and its own Node + Chrome.
        cmd = [str(HF_CMD), "render", f"--output={job['out']}"]
        if job.get("draft") is True:
            cmd.append("--quality=draft")
        if job.get("crf") is not None:
            cmd.append(f"--crf={job['crf']}")
        if job.get("concurrency") is not None:
            cmd.append(f"--workers={job['concurrency']}")
        return cmd
    npx = shutil.which("npx") or "npx"
    cmd = [npx, "remotion", "render", job["composition"], job["out"]]
    if job.get("props"):
        cmd.append(f"--props={job['props']}")
    for flag in ("scale", "crf", "concurrency"):
        if job.get(flag) is not None:
            cmd.append(f"--{flag}={job[flag]}")
    return cmd


def _run_logged(cmd: list[str], log: Path, deadline: float) -> int:
    """One npx call in the studio, logged, stopped at the job's deadline. Returns its exit code."""
    with open(log, "ab") as fh:
        fh.write(("\n[film_door] " + " ".join(cmd[1:]) + "\n").encode("utf-8", "replace"))
        fh.flush()
        proc = subprocess.Popen(cmd, cwd=str(STUDIO), stdin=subprocess.DEVNULL,
                                stdout=fh, stderr=subprocess.STDOUT)
        try:
            return proc.wait(timeout=max(1, int(deadline - time.monotonic())))
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                               capture_output=True, check=False)
            else:
                proc.kill()
            fh.write(b"\n[film_door] passed its time limit and was stopped.\n")
            return -9


def _probe_stills(job: dict, *, _call=None) -> dict:
    """Bundle once, render each asked-for frame from that bundle, then drop the bundle.

    Returns {"stills": [paths that came out], "missed": {frame: why}} (+ "error" if bundling failed).
    """
    call = _call or _run_logged
    npx = shutil.which("npx") or "npx"
    log = Path(job["log"])
    deadline = time.monotonic() + int(job.get("limit_s") or PROBE_LIMIT_S)
    bundle = JOBS / job["job_id"] / "bundle"
    out_dir = Path(job["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    stills, missed = [], {}
    try:
        code = call([npx, "remotion", "bundle", f"--out-dir={bundle}"], log, deadline)
        if code != 0:
            return {"stills": [], "missed": {}, "error": f"bundling exited {code}"}
        for frame in job["frames"]:
            png = out_dir / f"frame_{frame:05d}.png"
            cmd = [npx, "remotion", "still", str(bundle), job["composition"], str(png), f"--frame={frame}"]
            if job.get("props"):
                cmd.append(f"--props={job['props']}")
            code = call(cmd, log, deadline)
            if code == 0 and png.is_file() and png.stat().st_size > 0:
                stills.append(str(png))
                continue
            missed[str(frame)] = ("the time limit stopped it" if code == -9
                                  else f"remotion exited {code}" if code else "no picture came out")
            if code == -9:
                break
    finally:
        shutil.rmtree(bundle, ignore_errors=True)   # a bundle copies all of public/: hundreds of MB
    return {"stills": stills, "missed": missed}


def _render(job: dict) -> int:
    """Run the render in the studio on the job's own clock. Returns the exit code."""
    log = Path(job["log"])
    Path(job["out"]).parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as fh:
        cwd = job.get("project_dir") or str(STUDIO)
        proc = subprocess.Popen(_render_cmd(job), cwd=cwd, stdin=subprocess.DEVNULL,
                                stdout=fh, stderr=subprocess.STDOUT)
        try:
            return proc.wait(timeout=int(job.get("limit_s") or RENDER_LIMIT_S))
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                               capture_output=True, check=False)
            else:
                proc.kill()
            fh.write(b"\n[film_door] render passed its time limit and was stopped.\n")
            return -9


def _wake_context(job: dict) -> str:
    if job["status"] == "done":
        note = (f" Its ledger receipt did NOT write ({job['receipt_error']}), so add it by hand."
                if job.get("receipt_error") else "")
        return (f"[Film door] Your film '{job['title']}' finished rendering: {job['out']} "
                f"(job {job['job_id']}). Look at its frames yourself before you give it to anyone.{note}")
    return (f"[Film door] Your film '{job['title']}' did NOT render (job {job['job_id']}): "
            f"{job.get('error', 'unknown')}. Read film_render_status for the log tail.")


def _arm_wake(job: dict) -> dict:
    import httpx
    from dotenv import dotenv_values
    key = os.getenv("ANAM_API_KEY") or dotenv_values(ROOT / ".env").get("ANAM_API_KEY") or ""
    fire_at = (_now() + timedelta(seconds=WAKE_DELAY_S)).isoformat(timespec="seconds")
    port = os.getenv("ANAM_PORT") or dotenv_values(ROOT / ".env").get("ANAM_PORT") or "8790"
    resp = httpx.post(f"http://127.0.0.1:{port}/api/autowake/timers", timeout=30, trust_env=False,
                      headers={"Authorization": "Bearer " + key},
                      json={"identity": job["made_by"], "fire_at": fire_at,
                            "context": _wake_context(job), "wake_session": True})
    resp.raise_for_status()
    body = resp.json()
    return {"timer_id": body.get("id"), "fire_at": body.get("fire_at")}


def _finish_probe(job: dict, _probe_fn=None) -> dict:
    """Law 7: a look, not a made thing. No receipt, no wake; the maker reads status()."""
    try:
        result = (_probe_fn or _probe_stills)(job)
    except Exception as exc:  # the runner must always land a status
        result = {"stills": [], "missed": {}, "error": f"probe could not start: {exc}"}
    for key in ("stills", "missed", "error"):
        if key in result:
            job[key] = result[key]
    job["finished_at"] = _now().isoformat(timespec="seconds")
    job["status"] = "done" if job.get("stills") else "failed"
    if job["status"] == "failed":
        job.setdefault("error", "no frame came out")
        job["log_tail"] = _tail(job["log"])
    _write_job(job)
    return job


def run(job_id: str, *, _render_fn=None, _arm=None) -> dict:
    """The runner's whole life: render, receipt, wake. Always leaves a final status."""
    from services import studio_ledger

    job = _read_job(job_id)
    if job.get("status") != "queued":
        return job
    job["log"] = job.get("log") or str(JOBS / job_id / "render.log")
    job["status"] = "rendering"
    job["started_at"] = _now().isoformat(timespec="seconds")
    _write_job(job)
    if job.get("kind") == "stills":
        return _finish_probe(job, _render_fn)
    try:
        code = (_render_fn or _render)(job)
    except Exception as exc:  # the runner must always land a status
        code, job["error"] = -1, f"render could not start: {exc}"
    out = Path(job["out"])
    job["exit_code"] = code
    job["finished_at"] = _now().isoformat(timespec="seconds")
    if code == 0 and out.is_file() and out.stat().st_size > 0:
        job["status"] = "done"
        job["bytes"] = out.stat().st_size
        studio = job.get("studio") or "remotion"
        try:
            # road "hyperframes" reads as "other" until it is added to studio_ledger.MADE_ROADS.
            receipt = studio_ledger.append_made(
                str(out), made_by=job["made_by"], made_for=job.get("made_for", ""), road=studio,
                source=f"{studio} render {job['composition']} (film door job {job_id})",
                draft=job.get("draft"),
                made_from=[studio_ledger._ledger_name(Path(job["props"]))] if job.get("props") else None,
                title=job["title"])
            job["receipt_written"] = receipt["written"]
        except studio_ledger.LedgerRefused as exc:
            job["receipt_written"], job["receipt_error"] = False, str(exc)
        except Exception as exc:  # a locked mp4 or a ledger OSError must not strand the job
            job["receipt_written"] = False
            job["receipt_error"] = f"{type(exc).__name__}: {exc}"
    else:
        job["status"] = "failed"
        job.setdefault("error", "the time limit stopped it" if code == -9
                       else f"{job.get('studio') or 'remotion'} exited {code}" if code
                       else "no film file came out")
        job["log_tail"] = _tail(job["log"])
    try:
        job["wake"] = (_arm or _arm_wake)(job)
    except Exception as exc:
        job["wake"] = {"error": f"couldn't arm the wake timer: {exc}"}
    _write_job(job)
    return job


if __name__ == "__main__":
    run(sys.argv[1])
