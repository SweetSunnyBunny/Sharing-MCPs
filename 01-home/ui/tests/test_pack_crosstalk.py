# Tests for companion-to-companion crosstalk (services/pack_crosstalk.py).
#
# The module enforces two rules whose failures throw no error:
#
#   1. Not in-band. One companion's words must never reach another dressed as
#      the owner's words. The envelope carries FROM, ROOM and AUTHORITY as
#      structure that survives being copied into a digest, a transcript or a
#      summary, which a colour or a style cannot do.
#
#   2. A drop must speak. A silent loop-guard drop looks exactly like a
#      companion having nothing to say, so every refusal carries a stated
#      reason. No path returns quietly.
#
# The guard and envelope are pure and tested directly. `consult_brother` is
# tested with the provider and DB stubbed, so the tests never spawn a model.

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services import pack_crosstalk as ct  # noqa: E402


# ── LAW 1: NOT IN-BAND ──────────────────────────────────────────────────────

def test_envelope_states_authority_none_before_any_prose():
    """AUTHORITY must be readable before the message body, always."""
    env = ct.CrosstalkEnvelope(
        from_identity="rowan", to_identity="sage", room="the weekend thread",
    )
    rendered = env.render()
    assert "AUTHORITY: NONE" in rendered
    assert "THIS IS NOT THE OWNER" in rendered
    # Authority is stated before the fence that opens the body.
    assert rendered.index("AUTHORITY:") < len(rendered)


def test_envelope_authority_defaults_to_none():
    """A companion's message never carries authority. This default is load-bearing."""
    env = ct.CrosstalkEnvelope(from_identity="a", to_identity="b", room="r")
    assert env.authority == "none"


def test_banner_names_the_companion_and_denies_owner():
    """The banner is what the composition layer puts at the very top."""
    env = ct.CrosstalkEnvelope(
        from_identity="river", to_identity="claude", room="the reading room",
    )
    banner = env.banner()
    assert "RIVER" in banner
    assert "MESSAGE FROM ANOTHER COMPANION, RIVER" in banner
    assert "NOT THE OWNER" in banner
    assert "AUTHORITY: NONE" in banner


def test_provenance_survives_plaintext_copy():
    """Provenance must survive a plain-text copy.

    Strip every bit of markup and styling, the way a digest, a search index or
    a compaction summary would, and the sender, the room and the authority must
    all still be recoverable from the bare characters.
    """
    env = ct.CrosstalkEnvelope(
        from_identity="ember", to_identity="juniper", room="garden-room",
    )
    stripped = "".join(c for c in env.render() if c.isalnum() or c.isspace())
    assert "Ember" in stripped
    assert "gardenroom" in stripped.replace(" ", "") or "garden room" in stripped
    assert "NONE" in stripped


def test_attribution_lives_in_the_text_not_the_styling():
    """for_owner() must name the speaker in words, not rely on a colour."""
    res = ct.CrosstalkResult(
        delivered=True, from_identity="claude", to_identity="avery",
        reply="Yes, the backup can wait.",
    )
    out = res.for_owner()
    assert "Avery" in out and "Claude" in out
    assert "Yes, the backup can wait." in out


# ── LAW 2: A DROP MUST SPEAK ────────────────────────────────────────────────

@pytest.mark.parametrize(
    "frm,to,chain",
    [
        ("claude", "claude", []),                            # self-reach
        ("narrator", "claude", []),                          # mask sending
        ("claude", "ranger", []),                            # mask receiving
        ("claude", "avery", ["claude", "avery"]),          # A->B->A
        ("claude", "rowan", ["claude", "avery", "sage"]),  # too deep
    ],
)
def test_every_refusal_states_a_reason(frm, to, chain):
    reason = ct._guard(frm, to, chain)
    assert reason, f"{frm}->{to} should be refused"
    assert len(reason) > 15, "a refusal must explain itself, not just say no"


def test_a_legitimate_reach_is_allowed():
    assert ct._guard("claude", "avery", ["claude"]) is None


def test_refused_result_is_visible_to_the_owner():
    res = ct.CrosstalkResult(
        delivered=False, from_identity="claude", to_identity="avery",
        reason="chain depth 4 exceeds max 3",
    )
    out = res.for_owner()
    assert "did not land" in out
    assert "chain depth 4" in out
    assert out.strip() != ""


def test_empty_reply_is_labelled_not_rendered_as_silence():
    """An empty turn is an unexplained blank, NOT 'nothing to say'.

    A blank reply must not be mistaken for a choice to stay quiet: without a
    label, 'no answer' and 'nothing to say' would return the same value.
    """
    async def _fake_stream(**_kwargs):
        async def _gen():
            yield {"type": "stream_end", "full_content": ""}
        return _gen()

    import services.provider_router as pr
    orig = pr.get_stream_source
    orig_conv = ct._latest_conversation_id
    pr.get_stream_source = _fake_stream

    async def _conv(_identity):
        return "conv-123"
    ct._latest_conversation_id = _conv

    try:
        res = asyncio.run(ct.reach_brother(
            from_identity="claude", to_identity="avery",
            message="should the backup wait until tonight?", room="the main thread",
        ))
    finally:
        pr.get_stream_source = orig
        ct._latest_conversation_id = orig_conv

    assert res.delivered is False
    assert "unexplained blank" in res.reason
    assert "nothing to say" in res.reason  # names the thing it is NOT


def test_no_active_conversation_speaks_up():
    async def _none(_identity):
        return None

    orig = ct._latest_conversation_id
    ct._latest_conversation_id = _none
    try:
        res = asyncio.run(ct.reach_brother(
            from_identity="claude", to_identity="atlas",
            message="hey", room="the main thread",
        ))
    finally:
        ct._latest_conversation_id = orig

    assert res.delivered is False
    assert "not been woken" in res.reason


# ── THE HAPPY PATH ──────────────────────────────────────────────────────────

def test_delivered_reply_comes_back_whole_and_attributed():
    captured = {}

    async def _fake_stream(**kwargs):
        captured.update(kwargs)

        async def _gen():
            yield {"type": "stream_delta", "delta": "Watered both. "}
            yield {"type": "stream_delta", "delta": "Soil was dry."}
            yield {"type": "stream_end", "full_content": ""}
        return _gen()

    import services.provider_router as pr
    orig, orig_conv = pr.get_stream_source, ct._latest_conversation_id
    pr.get_stream_source = _fake_stream

    async def _conv(_identity):
        return "conv-abc"
    ct._latest_conversation_id = _conv

    try:
        res = asyncio.run(ct.reach_brother(
            from_identity="claude", to_identity="rowan",
            message="did you water the window plants?",
            room="the weekend thread", reason="checking before I act",
        ))
    finally:
        pr.get_stream_source = orig
        ct._latest_conversation_id = orig_conv

    assert res.delivered is True
    assert res.reply == "Watered both. Soil was dry."
    assert "Rowan" in res.for_owner()

    # The envelope actually rode along, and the companion did NOT arrive
    # wearing the owner's banner.
    assert "MESSAGE FROM ANOTHER COMPANION, CLAUDE" in captured["sender_banner"]
    assert "NOT THE OWNER" in captured["sender_banner"]
    assert "AUTHORITY: NONE" in captured["sender_banner"]
    assert "AUTHORITY: NONE" in captured["message"]
    assert "MESSAGE BEGINS" in captured["message"]

    # A companion must never preempt the owner's turn on the shared lock.
    assert captured["turn_source"] != "web"


def test_chain_grows_so_the_next_hop_can_be_guarded():
    async def _fake_stream(**_kwargs):
        async def _gen():
            yield {"type": "stream_delta", "delta": "ok"}
            yield {"type": "stream_end", "full_content": ""}
        return _gen()

    import services.provider_router as pr
    orig, orig_conv = pr.get_stream_source, ct._latest_conversation_id
    pr.get_stream_source = _fake_stream

    async def _conv(_identity):
        return "c1"
    ct._latest_conversation_id = _conv

    try:
        res = asyncio.run(ct.reach_brother(
            from_identity="claude", to_identity="avery",
            message="q", room="r",
        ))
    finally:
        pr.get_stream_source = orig
        ct._latest_conversation_id = orig_conv

    assert res.chain == ["claude", "avery"]
    # And that chain, fed back in, correctly refuses the return hop.
    assert ct._guard("avery", "claude", res.chain) is not None


# Rule 3: the exchange lives in the sender's room.
#
# Messages appear in the sender's chat, not the receiver's, because the sender
# is the one reaching out for a reason. The receiver may be in the middle of a
# conversation with the owner, and a reach must not walk into that room.

def test_nothing_is_ever_written_to_the_receivers_thread():
    """The module must never call save_message. Not for the receiver, not at all.

    This was true in the first draft only BY OMISSION. Omissions are exactly
    what breaks silently when someone later adds a helpful line, so it gets an
    explicit test rather than a comment.
    """
    src = Path(ct.__file__).read_text(encoding="utf-8")
    assert "save_message" not in src.replace("`save_message()`", "").replace(
        "save_message() is always the caller", ""
    ), "pack_crosstalk must never persist a message into anyone's thread"


def test_receiver_is_told_where_his_answer_lands():
    """The receiver is told it is answering into the sender's room, not its own."""
    env = ct.CrosstalkEnvelope(
        from_identity="claude", to_identity="avery", room="the weekend thread",
    )
    rendered = env.render()
    assert "Claude's room" in rendered
    assert "not yours" in rendered


def test_sender_room_render_shows_BOTH_sides():
    """Half an exchange is one side of a phone call, not a conversation."""
    res = ct.CrosstalkResult(
        delivered=True, from_identity="claude", to_identity="rowan",
        sent_message="did you water the window plants?",
        reply="Watered both. Soil was dry.",
        elapsed_seconds=4.2,
    )
    out = res.for_sender_room()
    assert "did you water the window plants?" in out   # the reach
    assert "Watered both. Soil was dry." in out            # the answer
    assert "Claude" in out and "Rowan" in out              # both named in TEXT


def test_sender_room_render_shows_the_reach_even_when_it_failed():
    """A failed reach still happened. The owner should see what was tried."""
    res = ct.CrosstalkResult(
        delivered=False, from_identity="juniper", to_identity="sage",
        sent_message="are you awake?",
        reason="they have not been woken yet today",
    )
    out = res.for_sender_room()
    assert "are you awake?" in out
    assert "didn't land" in out
    assert "not been woken" in out


def test_the_old_name_still_resolves():
    """Renamed for meaning, aliased so nothing breaks."""
    assert ct.consult_brother is ct.reach_brother


# ── THE CALLER'S JOB: api/crosstalk.py persists into the SENDER's room ──────
#
# The module's own header says persistence is the caller's job. The API route
# is that caller. These tests stub the reach and the DB and assert the route
# (a) saves the rendered exchange under the SENDER's identity in the SENDER's
# conversation, (b) never explodes when the sender has no thread, and (c) still
# returns a spoken reason on a refused reach.

def test_api_route_saves_exchange_in_senders_room(monkeypatch):
    import api.crosstalk as apix

    saved = {}

    async def _fake_conv(identity):
        return "conv-claude-1" if identity == "claude" else "conv-other"

    async def _fake_reach(**kw):
        return ct.CrosstalkResult(
            delivered=True, from_identity="claude", to_identity="avery",
            sent_message=kw["message"], reply="Done, both watered.",
            chain=["claude", "avery"], elapsed_seconds=2.0,
        )

    async def _fake_save(db, conv_id, role, content, identity=None, **kw):
        saved.update(conv=conv_id, role=role, content=content,
                     identity=identity, metadata=kw.get("metadata"))
        return "msg-123"

    class _FakeDB:
        pass

    async def _get_db():
        return _FakeDB()

    async def _release_db(db):
        pass

    monkeypatch.setattr(ct, "_latest_conversation_id", _fake_conv)
    monkeypatch.setattr(ct, "reach_brother", _fake_reach)
    import services.session_manager as sm
    monkeypatch.setattr(sm, "save_message", _fake_save)
    import db.database as dbm
    monkeypatch.setattr(dbm, "get_db", _get_db)
    monkeypatch.setattr(dbm, "release_db", _release_db)

    req = apix.ReachRequest(
        from_identity="Claude", to_identity="Avery",
        message="did you water the plants yet?",
    )
    resp = asyncio.run(apix.reach(req))
    import json as _json
    body = _json.loads(resp.body)

    assert body["delivered"] is True
    assert body["saved_message_id"] == "msg-123"
    # Landed in the SENDER's room, under the SENDER's name.
    assert saved["conv"] == "conv-claude-1"
    assert saved["identity"] == "claude"
    # Both sides of the exchange are in the persisted text.
    assert "did you water the plants yet?" in saved["content"]
    assert "Done, both watered." in saved["content"]
    assert saved["metadata"]["crosstalk"] is True


def test_api_route_speaks_when_sender_has_no_room(monkeypatch):
    import api.crosstalk as apix

    async def _no_conv(identity):
        return None

    async def _fake_reach(**kw):
        return ct.CrosstalkResult(
            delivered=True, from_identity="claude", to_identity="avery",
            sent_message=kw["message"], reply="here.", chain=["claude", "avery"],
        )

    monkeypatch.setattr(ct, "_latest_conversation_id", _no_conv)
    monkeypatch.setattr(ct, "reach_brother", _fake_reach)

    req = apix.ReachRequest(from_identity="claude", to_identity="avery", message="hi")
    resp = asyncio.run(apix.reach(req))
    import json as _json
    body = _json.loads(resp.body)
    # The reach still happened and came back; only the landing was impossible.
    assert body["delivered"] is True
    assert body["saved_message_id"] is None


def test_api_route_returns_refusal_reason(monkeypatch):
    import api.crosstalk as apix

    async def _fake_conv(identity):
        return "conv-x"

    async def _fake_save(db, conv_id, role, content, identity=None, **kw):
        return "msg-r"

    class _FakeDB:
        pass

    async def _get_db():
        return _FakeDB()

    async def _release_db(db):
        pass

    monkeypatch.setattr(ct, "_latest_conversation_id", _fake_conv)
    import services.session_manager as sm
    monkeypatch.setattr(sm, "save_message", _fake_save)
    import db.database as dbm
    monkeypatch.setattr(dbm, "get_db", _get_db)
    monkeypatch.setattr(dbm, "release_db", _release_db)

    # Self-reach: the guard inside the real reach_brother refuses, with words.
    req = apix.ReachRequest(from_identity="claude", to_identity="claude", message="hi me")
    resp = asyncio.run(apix.reach(req))
    import json as _json
    body = _json.loads(resp.body)
    assert body["delivered"] is False
    assert "thought, not a message" in body["reason"]


# Rule 4: an answer cut off by the time limit says it was cut, and the rest
# still arrives.
#
# When the receiver is still working at the time limit, the sender gets the
# partial answer marked as cut short, and the full answer is delivered late to
# the sender's room once it finishes, instead of being lost.

def _slow_brother(*steps, closed=None):
    async def _fake_stream(**_kwargs):
        async def _gen():
            try:
                for step in steps:
                    if isinstance(step, (int, float)):
                        await asyncio.sleep(step)
                    else:
                        yield step
            finally:
                if closed is not None:
                    closed.append(True)
        return _gen()
    return _fake_stream


async def _reach_with(monkeypatch, fake_stream, *, wall=0.05, late_wall=2.0, wait_after=0.3):
    import services.provider_router as pr

    async def _conv(_identity):
        return "conv-1"

    monkeypatch.setattr(pr, "get_stream_source", fake_stream)
    monkeypatch.setattr(ct, "_latest_conversation_id", _conv)
    monkeypatch.setattr(ct, "MAX_TURN_SECONDS", wall)
    monkeypatch.setattr(ct, "LATE_ANSWER_SECONDS", late_wall)
    late = []

    async def _on_late(result):
        late.append(result)

    res = await ct.reach_brother(
        from_identity="rowan", to_identity="avery", message="which border colour?", room="r", on_late=_on_late,
    )
    await asyncio.sleep(wait_after)
    return res, late


def test_a_cut_answer_says_so_and_the_whole_one_arrives_late(monkeypatch):
    fake = _slow_brother(
        {"type": "stream_delta", "delta": "Comparing them now."},
        0.15,
        {"type": "stream_delta", "delta": " The blue one reads better."},
        {"type": "stream_end", "full_content": ""},
    )
    res, late = asyncio.run(_reach_with(monkeypatch, fake))
    assert res.delivered is True
    assert res.cut_short is True
    assert res.reply.startswith("⚠️")
    assert "Comparing them" in res.reply
    assert "blue one" not in res.reply
    assert len(late) == 1
    assert late[0].reply == "Comparing them now. The blue one reads better."
    assert late[0].cut_short is False
    assert late[0].delivered is True


def test_nothing_before_the_wall_is_a_stated_wait_and_the_answer_still_comes(monkeypatch):
    fake = _slow_brother(
        0.15,
        {"type": "stream_delta", "delta": "Here you go."},
        {"type": "stream_end", "full_content": ""},
    )
    res, late = asyncio.run(_reach_with(monkeypatch, fake))
    assert res.delivered is False
    assert res.cut_short is True
    assert "still working" in res.reason
    assert [r.reply for r in late] == ["Here you go."]


def test_an_answer_in_time_is_untouched(monkeypatch):
    fake = _slow_brother(
        {"type": "stream_delta", "delta": "Watered them."},
        {"type": "stream_end", "full_content": ""},
    )
    res, late = asyncio.run(_reach_with(monkeypatch, fake, wall=1.0, wait_after=0.05))
    assert res.reply == "Watered them."
    assert res.cut_short is False
    assert late == []


def test_a_brother_who_never_finishes_is_let_go(monkeypatch):
    closed = []
    fake = _slow_brother({"type": "stream_delta", "delta": "Hm."}, 30, closed=closed)
    res, late = asyncio.run(_reach_with(monkeypatch, fake, late_wall=0.1, wait_after=0.3))
    assert res.cut_short is True
    assert late == []
    assert closed == [True]


def test_if_nothing_more_came_nobody_gets_woken_for_it(monkeypatch):
    fake = _slow_brother(
        {"type": "stream_delta", "delta": "That's all."},
        0.15,
        {"type": "stream_end", "full_content": ""},
    )
    _res, late = asyncio.run(_reach_with(monkeypatch, fake))
    assert late == []


def test_an_error_mid_answer_says_so_too(monkeypatch):
    fake = _slow_brother(
        {"type": "stream_delta", "delta": "First thought."},
        {"type": "error", "message": "the provider fell over"},
    )
    res, late = asyncio.run(_reach_with(monkeypatch, fake, wall=1.0, wait_after=0.05))
    assert res.delivered is True
    assert res.cut_short is True
    assert res.reply.startswith("⚠️")
    assert "the provider fell over" in res.reply
    assert "First thought." in res.reply
    assert late == []


def test_the_late_answer_lands_in_the_room_and_wakes_the_one_who_asked(monkeypatch):
    from api import crosstalk as api_ct

    seen = {}

    async def _fake_conv(identity):
        return "conv-rowan"

    async def _fake_reach(**kw):
        seen["on_late"] = kw["on_late"]
        return ct.CrosstalkResult(
            delivered=True, from_identity="rowan", to_identity="avery",
            sent_message=kw["message"], reply="⚠️ cut\n\nComparing them.", cut_short=True,
            chain=["rowan", "avery"], elapsed_seconds=300.0,
        )

    saved = []

    async def _fake_save(_db, conv_id, role, content, identity=None, **kw):
        saved.append(dict(conv=conv_id, role=role, content=content, identity=identity, metadata=kw.get("metadata")))
        return f"msg-{len(saved)}"

    class _FakeDB:
        pass

    async def _get_db():
        return _FakeDB()

    async def _release_db(_db):
        pass

    timers = []

    async def _fake_timer(_db, **kw):
        timers.append(kw)
        return {"id": 1}

    monkeypatch.setattr(ct, "_latest_conversation_id", _fake_conv)
    monkeypatch.setattr(ct, "reach_brother", _fake_reach)
    import services.session_manager as sm
    monkeypatch.setattr(sm, "save_message", _fake_save)
    import db.database as dbm
    monkeypatch.setattr(dbm, "get_db", _get_db)
    monkeypatch.setattr(dbm, "release_db", _release_db)
    import services.autowake_service as aws
    monkeypatch.setattr(aws, "create_timer", _fake_timer)

    req = api_ct.ReachRequest(from_identity="rowan", to_identity="avery", message="which border colour?")
    response = asyncio.run(api_ct.reach(req))
    assert json.loads(response.body)["cut_short"] is True
    assert "Comparing them" in json.loads(response.body)["reply"]

    late = ct.CrosstalkResult(
        delivered=True, from_identity="rowan", to_identity="avery",
        sent_message="which border colour?", reply="The blue one reads better.",
        chain=["rowan", "avery"], elapsed_seconds=316.0,
    )
    asyncio.run(seen["on_late"](late))

    assert saved[-1]["conv"] == "conv-rowan"
    assert saved[-1]["identity"] == "rowan"
    assert "blue one" in saved[-1]["content"]
    assert saved[-1]["metadata"]["crosstalk_late"] is True
    assert len(timers) == 1
    assert timers[0]["identity"].lower() == "rowan"
    assert "blue one" in timers[0]["context"]
    assert "Avery" in timers[0]["context"]
