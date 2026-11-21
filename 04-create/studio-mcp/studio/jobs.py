"""The job door: long work (timing a song, rendering a video, painting a figure) runs OUTSIDE the
tool call, as a detached process, and is read back by its job id.

Why: an MCP tool call should answer in seconds. A song takes a minute or two to time and a
video a few minutes to render, so a tool starts a job, answers at once with a ``job_id``, and
``film_render_status(job_id, wait_s=40)`` reads how it is going. Nobody writes a sleep loop.

Laws:
1. One job record per job: ``STUDIO_HOME/jobs/<job_id>/job.json`` (plain JSON) and ``job.log``.
2. From the spawn on, job.json belongs to the runner. The tool that started it never writes it again.
3. One heavy job at a time (``heavy_lock``), run below normal priority, so the computer stays usable.
4. Every job ends with a status, ``done`` or ``failed``, and a failed one carries its log's last lines.
5. A finished whole-song video is COPIED into the output folder by one plain rule (``land``);
   a draft never is. Nothing is overwritten.
6. When a job ends, an optional hook command runs (``on_job_done`` in studio.config.json), so a
   companion app can wake the maker. With no hook configured it does nothing.

The runner is ``python -m studio.jobs <job_id>``. Each job kind names the function that does
its work in ``RUNNERS``; that function takes the job dict and returns fields to add to it.
"""

from __future__ import annotations

import contextlib
import importlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .common import StudioRefused, below_normal_priority, maker as maker_label, slug

LOG_TAIL_CHARS = 1500
HEAVY_LOCK_NAME = "heavy.lock"
HEAVY_WAIT_S = 3 * 3600
HOOK_TIMEOUT_S = 60
MAX_WAIT_S = 40
_JOB_ID = re.compile(r"[a-z0-9_]{1,40}-\d{14}-[0-9a-f]{4}")

# kind -> "module:function" (module relative to this package). Modules add their own kinds.
RUNNERS: dict[str, str] = {
    "song_prepare": "songs:run_prepare_job",
    "lyric_video": "hyperframes:run_lyric_video_job",
    "render": "hyperframes:run_render_job",
    "snapshot": "hyperframes:run_snapshot_job",
    "figure_clip": "figures:run_figure_clip_job",
    "clawd_clip": "clawd:run_clawd_clip_job",
    "still_shot": "depth:run_still_shot_job",
    "dress": "dress:run_dress_job",
}


def now() -> datetime:
    return datetime.now(timezone.utc)


def stamp() -> str:
    return now().isoformat(timespec="seconds")


def _jobs_dir() -> Path:
    d = config.load().jobs_dir
    d.mkdir(parents=True, exist_ok=True)
    return d


def job_folder(job_id: str) -> Path:
    if not _JOB_ID.fullmatch(str(job_id or "")):
        raise StudioRefused(f"'{job_id}' isn't a studio job id.")
    return _jobs_dir() / job_id


def new_job_id(maker: str) -> str:
    return f"{slug(maker, 40) or 'companion'}-{now().strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(2)}"


def write(job: dict) -> None:
    """Swap job.json in whole (a reader never sees half a file). Windows gets a few tries:
    it refuses the swap while another process has the file open."""
    path = job_folder(job["job_id"]) / "job.json"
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


def read(job_id: str) -> dict:
    path = job_folder(job_id) / "job.json"
    for attempt in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise StudioRefused(f"No studio job '{job_id}'.") from None
        except (OSError, ValueError):
            time.sleep(0.05 * (attempt + 1))
    raise StudioRefused(f"Job '{job_id}' could not be read just now; ask again.")


def update(job: dict, **fields) -> dict:
    """The runner's own way to record progress (stage, numbers). Only the runner calls this."""
    job.update(fields)
    write(job)
    return job


def tail(path: str | Path, chars: int = LOG_TAIL_CHARS) -> str:
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-chars:]


def log_line(job: dict, text: str) -> None:
    try:
        with open(job["log"], "a", encoding="utf-8") as fh:
            fh.write(f"[{datetime.now().strftime('%H:%M:%S')}] {text}\n")
    except (OSError, KeyError):
        pass


# ── starting a job ─────────────────────────────────────────────────────────

def _spawn_runner(job_id: str, log: Path) -> int:
    flags = 0
    kwargs = {}
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | 0x00004000  # below normal
    else:
        kwargs["start_new_session"] = True
    with open(log, "ab") as fh:
        proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-m", "studio.jobs", job_id],
            cwd=str(config.PACKAGE_ROOT), stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT,
            creationflags=flags, close_fds=True, env=dict(os.environ), **kwargs)
    return proc.pid


def start(kind: str, maker: str, title: str, payload: dict | None = None, *, heavy: bool = True,
          _spawn=None) -> dict:
    """Write a queued job and hand it to a detached runner. Returns the job record at once."""
    if kind not in RUNNERS:
        raise StudioRefused(f"There is no job kind '{kind}'.")
    who = maker_label(maker)
    job_id = new_job_id(who)
    folder = job_folder(job_id)
    folder.mkdir(parents=True, exist_ok=True)
    job = {
        "job_id": job_id, "kind": kind, "made_by": who, "title": " ".join(str(title or "").split())[:120],
        "heavy": bool(heavy), "status": "queued", "created_at": stamp(),
        "log": str(folder / "job.log"), **(payload or {}),
    }
    write(job)
    pid = (_spawn or _spawn_runner)(job_id, Path(job["log"]))
    with contextlib.suppress(OSError):
        (folder / "runner.pid").write_text(str(pid), encoding="ascii")
    return dict(job, runner_pid=pid)


# ── reading jobs back ──────────────────────────────────────────────────────

def status(job_id: str) -> dict:
    job = read(job_id)
    if job.get("status") in ("queued", "running"):
        job["log_tail"] = tail(job.get("log", ""))[-600:]
        pid_file = job_folder(job_id) / "runner.pid"
        try:
            pid = int(pid_file.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            pid = 0
        if pid and not pid_alive(pid) and job.get("status") in ("queued", "running"):
            job["note"] = ("The runner for this job is no longer running, but it never recorded an end. "
                           "It may have been stopped (a restart, or the computer slept). Start it again.")
    return job


def wait(job_id: str, wait_s=0) -> dict:
    """Wait up to wait_s (at most 40) for a job to end, then answer."""
    try:
        wait_s = max(0.0, min(float(wait_s or 0), MAX_WAIT_S))
    except (TypeError, ValueError):
        raise StudioRefused("wait_s should be a number of seconds, 0 to 40.") from None
    deadline = time.monotonic() + wait_s
    while True:
        job = status(job_id)
        if job.get("status") in ("done", "failed") or time.monotonic() >= deadline or job.get("note"):
            return job
        time.sleep(1.5)


def jobs_for(maker: str = "", limit: int = 5) -> list[dict]:
    d = _jobs_dir()
    who = slug(maker_label(maker), 40) if maker else ""
    pattern = f"{who}-*/job.json" if who else "*/job.json"
    found = sorted(d.glob(pattern), key=lambda p: p.parent.name.split("-")[-2] if "-" in p.parent.name else "",
                   reverse=True)
    out = []
    for p in found[: max(1, min(int(limit or 5), 50))]:
        with contextlib.suppress(OSError, ValueError):
            job = json.loads(p.read_text(encoding="utf-8"))
            out.append({k: job.get(k) for k in ("job_id", "kind", "title", "status", "stage",
                                                 "created_at", "finished_at", "out", "landed", "error")
                        if job.get(k) not in (None, "")})
    return out


# ── pieces a runner uses ───────────────────────────────────────────────────

def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        proc = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
        return str(pid) in (proc.stdout or "")
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


@contextlib.contextmanager
def heavy_lock(job: dict, *, _sleep=time.sleep, wait_s: float = HEAVY_WAIT_S):
    """One heavy job at a time. A lock left by a process that died is taken over."""
    lock = _jobs_dir() / HEAVY_LOCK_NAME
    deadline = time.monotonic() + wait_s
    announced = False
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="ascii") as fh:
                fh.write(f"{os.getpid()} {job['job_id']}")
            break
        except FileExistsError:
            try:
                holder = lock.read_text(encoding="ascii").split()
                pid = int(holder[0]) if holder else 0
            except (OSError, ValueError):
                pid = 0
            if pid and not pid_alive(pid):
                lock.unlink(missing_ok=True)
                continue
            if time.monotonic() > deadline:
                raise RuntimeError("Another heavy studio job held the studio for hours; this one gave up waiting.")
            if not announced:
                update(job, stage="waiting for another studio job to finish")
                announced = True
            _sleep(3)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def run_logged(job: dict, cmd: list[str], *, cwd: str | Path | None = None, env: dict | None = None,
               timeout: float = 3 * 3600) -> int:
    """Run one command with its output in the job's log, stopped at its time limit. Returns its exit code."""
    log = Path(job["log"])
    shown = " ".join(str(c) for c in cmd)
    with open(log, "ab") as fh:
        fh.write(f"\n[studio] {shown}\n".encode("utf-8", "replace"))
        fh.flush()
        try:
            proc = subprocess.Popen([str(c) for c in cmd], cwd=str(cwd) if cwd else None, env=env,
                                    stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT)
        except FileNotFoundError:
            fh.write(f"[studio] {cmd[0]} was not found.\n".encode("utf-8", "replace"))
            return 127
        try:
            return proc.wait(timeout=max(1, int(timeout)))
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
            else:
                proc.kill()
            fh.write(b"\n[studio] passed its time limit and was stopped.\n")
            return -9


def land(path: Path, *, whole_song: bool, song_title: str = "", draft: bool = False) -> str:
    """Copy a finished video into the output folder by the one rule. Returns where it landed, or "".

    - A draft never lands.
    - A whole-song video (a lyric video or an assembled music video) lands in
      output_dir/<finished_folder_name>/ with landing="finished" (the default), or in
      output_dir/<Song_Title>/ with landing="per_song".
    - Anything else (a figure clip, a camera shot) lands in output_dir/clips/.
    Never over an existing file: a second copy gets _2, _3.
    """
    from .common import next_free
    if draft:
        return ""
    path = Path(path)
    if not path.is_file() or not path.stat().st_size:
        return ""
    s = config.load()
    if whole_song and s.landing == "per_song" and song_title:
        folder = s.output_dir / (re.sub(r"[^A-Za-z0-9]+", "_", song_title).strip("_")[:80] or "song")
    elif whole_song:
        folder = s.finished_dir
    else:
        folder = s.output_dir / "clips"
    dest = next_free(folder, path.stem, path.suffix)
    shutil.copy2(path, dest)
    return str(dest)


def _run_hook(job: dict) -> dict:
    """The optional "a job finished" hook. A no-op unless on_job_done is configured."""
    cmd = config.load().on_job_done
    if not cmd:
        return {}
    env = dict(os.environ, STUDIO_JOB_ID=job["job_id"], STUDIO_JOB_STATUS=job.get("status", ""),
               STUDIO_JOB_MAKER=job.get("made_by", ""), STUDIO_JOB_KIND=job.get("kind", ""))
    path = job_folder(job["job_id"]) / "job.json"
    try:
        proc = subprocess.run([*cmd, str(path)], capture_output=True, text=True, timeout=HOOK_TIMEOUT_S,
                              env=env, stdin=subprocess.DEVNULL)
        return {"ran": True, "exit_code": proc.returncode}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ran": False, "error": f"the on_job_done hook did not run: {exc}"}


def _runner_for(kind: str):
    target = RUNNERS.get(kind)
    if not target:
        raise RuntimeError(f"No runner for job kind '{kind}'.")
    module_name, func = target.split(":")
    module = importlib.import_module(f"{__package__}.{module_name}")
    return getattr(module, func)


def run(job_id: str, *, _fn=None) -> dict:
    """The runner's whole life. It always leaves a final status."""
    job = read(job_id)
    if job.get("status") != "queued":
        return job
    below_normal_priority()
    update(job, status="running", started_at=stamp())
    try:
        fn = _fn or _runner_for(job["kind"])
        if job.get("heavy"):
            with heavy_lock(job):
                update(job, stage="working")
                result = fn(job) or {}
        else:
            result = fn(job) or {}
        job.update(result)
        job["status"] = "failed" if job.get("error") else "done"
    except StudioRefused as exc:
        job.update(status="failed", error=str(exc))
    except Exception as exc:   # the runner must always land a status
        job.update(status="failed", error=f"{type(exc).__name__}: {exc}")
    job.pop("stage", None)
    job["finished_at"] = stamp()
    if job["status"] == "failed":
        job["log_tail"] = tail(job.get("log", ""))
    write(job)
    hook = _run_hook(job)
    if hook:
        job["hook"] = hook
        write(job)
    return job


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: python -m studio.jobs <job_id>", file=sys.stderr)
        return 2
    job = run(args[0])
    print(json.dumps({"job_id": job.get("job_id"), "status": job.get("status")}))
    return 0 if job.get("status") == "done" else 1


if __name__ == "__main__":
    raise SystemExit(main())
