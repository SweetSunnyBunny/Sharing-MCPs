"""anam.py: a small command line for companions to reach the local Anam server without hand-escaping curl JSON."""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


# A Windows console may use cp1252, which cannot print most kaomoji. The face
# command prints the face back after saving it, so without this it would save
# and then exit with an encoding error.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _setting(name: str, default: str = "") -> str:
    """A setting from the environment, else from the app's .env file, else the default."""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    try:
        with open(env_path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith(name + "="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'") or default
    except OSError:
        pass
    return default


def _api_key() -> str:
    """The auth middleware guards /api/ even on localhost (401 without a Bearer key)."""
    return _setting("ANAM_API_KEY")


BASE_URL = _setting("ANAM_BASE_URL", f"http://localhost:{_setting('ANAM_PORT', '8790')}").rstrip("/")


def _post(path: str, payload: dict, timeout: int = 10) -> dict:
    headers = {"Content-Type": "application/json"}
    key = _api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(
        BASE_URL + path,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def cmd_orb(args: argparse.Namespace) -> int:
    payload = {"identity": args.identity, "color": args.color}
    for field in ("shape", "motion", "intensity", "blend", "feeling", "kaomoji"):
        value = getattr(args, field, None)
        if value:
            payload[field] = value
    try:
        result = _post("/api/hub/orb", payload)
    except urllib.error.URLError as exc:
        print(f"Could not reach Anam at {BASE_URL}. Is the server running? ({exc})", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


def cmd_face(args: argparse.Namespace) -> int:
    # No POST route exists for faces (they're set via <face> tags in replies),
    # so write the face store directly. The server reads the same file and its
    # modification-time cache notices the change from another process.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from services.face_store import set_face
    set_face(args.identity.title(), args.face, args.note or "")
    print(f"{args.identity.title()} now shows {args.face}" + (f" ({args.note})" if args.note else ""))
    return 0


def cmd_reach(args: argparse.Namespace) -> int:
    """Reach another companion live and print the reply."""
    payload = {
        "from_identity": args.from_identity,
        "to_identity": args.to_identity,
        "message": args.message,
    }
    if args.reason:
        payload["reason"] = args.reason
    try:
        # A reply can take minutes: the server gives up at 300 s, so wait a little longer.
        result = _post("/api/crosstalk/reach", payload, timeout=320)
    except urllib.error.URLError as exc:
        print(f"Could not reach Anam at {BASE_URL}. Is the server running? ({exc})", file=sys.stderr)
        return 1
    if result.get("delivered"):
        print(f"{result['to'].title()} answered ({result.get('elapsed_seconds', '?')}s):\n")
        print(result.get("reply", ""))
    else:
        print(f"Not delivered: {result.get('reason', 'no reason given')}", file=sys.stderr)
    return 0 if result.get("delivered") else 1


def cmd_council(args: argparse.Namespace) -> int:
    """Open a council: you give a topic and every companion takes turns over several rounds."""
    payload = {
        "opened_by": args.identity,
        "topic": args.topic,
        "rounds": args.rounds,
    }
    if args.channel is not None:
        payload["channel_id"] = args.channel
    try:
        result = _post("/api/council/open", payload, timeout=30)
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = {}
        print(f"Council didn't open: {body.get('reason', exc)}", file=sys.stderr)
        return 1
    except urllib.error.URLError as exc:
        print(f"Could not reach Anam at {BASE_URL}. Is the server running? ({exc})", file=sys.stderr)
        return 1
    if result.get("started"):
        print(
            f"Council open. {result['opened_by']} called it, {result['rounds']} rounds, "
            f"Discord channel {result.get('channel_id') or '(none)'}.\n{result.get('note', '')}"
        )
        return 0
    print(f"Council didn't open: {result.get('reason', 'no reason given')}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="anam", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    orb = sub.add_parser("orb", help="set your Hearth emotion orb")
    orb.add_argument("identity", help="your name, e.g. atlas")
    orb.add_argument("color", help="the emotion's hex color, e.g. '#E8B84B'")
    orb.add_argument("shape", nargs="?", default=None, help="solid|ring|halo|crescent|pulse|cluster|ember|spire|fracture")
    orb.add_argument("motion", nargs="?", default=None, help="breathing|warble|spin|drift|still|slow-drift|hold-steady|fast-flicker|surge|tremor")
    orb.add_argument("--feeling", default=None, help="a few words shown to the owner under the orb (<=120 chars)")
    orb.add_argument("--kaomoji", default=None, help="your little face floating over the orb (<=24 chars)")
    orb.add_argument("--intensity", default=None, help="dull|normal|bright|neon")
    orb.add_argument("--blend", default=None, help="second hex color for the outer light, or dim/black (vignette)")
    orb.set_defaults(func=cmd_orb)

    face = sub.add_parser("face", help="set your little Hearth face (writes the face store)")
    face.add_argument("identity", help="your name, e.g. ember")
    face.add_argument("face", help="the ASCII face, e.g. '(ʘ‿ʘ)'")
    face.add_argument("--note", default=None, help="short caption shown when the owner taps the face")
    face.set_defaults(func=cmd_face)

    reach = sub.add_parser("reach", help="send another companion a message and print the reply; saved in your own conversation")
    reach.add_argument("from_identity", help="your name, e.g. claude")
    reach.add_argument("to_identity", help="the companion to message, e.g. river")
    reach.add_argument("message", help="what you want to say")
    reach.add_argument("--reason", default=None, help="one line saying why, sent along with the message")
    reach.set_defaults(func=cmd_reach)

    council = sub.add_parser("council", help="open a council: every companion takes turns in rounds, and the owner can read along")
    council.add_argument("identity", help="your name, e.g. claude (the one opening it)")
    council.add_argument("topic", help="the topic in full; it is used as your opening turn")
    council.add_argument("--rounds", type=int, default=3, help="how many rounds (1-5, default 3)")
    council.add_argument("--channel", default=None, help="Discord channel id; '' for no Discord mirror")
    council.set_defaults(func=cmd_council)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
