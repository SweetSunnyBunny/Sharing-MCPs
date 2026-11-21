"""The one rule for who a tool call is acting as.

A model types a tool's arguments, so a typed name proves nothing. Whoever routes
the call knows which companion is really speaking, and that companion's name is what goes in.
"""

# ANAM GUIDE: ACTING IDENTITY
# What: Overwrites a tool call's `identity` / `from_identity` with the companion actually speaking, so nobody can sign as another companion. `identity="pack"` stays allowed (the shared mind).
# Called by: services/anam_tool_gateway.py (every CLI companion's road) and services/mcp_bridge.py (the direct API and OpenAI roads, when a caller passes acting_identity).
# Edit here when: a new argument names the actor, or a new shared name joins "pack". Targets like to_identity must stay out of this list.
from __future__ import annotations

from config import IDENTITIES

ACTING_IDENTITY_ARGS = ("identity", "from_identity")
SHARED_IDENTITIES = {"pack"}


def force_acting_identity(schema: dict | None, arguments: dict | None, identity: str) -> dict:
    """Return a copy of arguments with the actor fields set to `identity`."""
    args = dict(arguments or {})
    props = (schema or {}).get("properties", {}) or {}
    canonical = next((name for name in IDENTITIES if name.lower() == identity.lower()), identity)
    for field in ACTING_IDENTITY_ARGS:
        prop = props.get(field)
        if not prop and field not in args:
            continue
        requested = str(args.get(field) or "").strip()
        if field == "identity" and requested.lower() in SHARED_IDENTITIES:
            continue
        choices = (prop or {}).get("enum", [])
        args[field] = next((x for x in choices if str(x).lower() == canonical.lower()), canonical)
    return args
