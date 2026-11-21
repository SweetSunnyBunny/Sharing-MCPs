"""StreamAccumulator puts a paragraph break between text blocks a tool call separates."""

from services.chat_flow import StreamAccumulator


def _run(events):
    acc = StreamAccumulator()
    for e in events:
        acc.observe(e)
    return acc.streamed_text()


def test_tool_call_between_text_blocks_makes_a_paragraph_break():
    text = _run([
        {"type": "stream_delta", "delta": "Opening the log."},
        {"type": "tool_use_start", "tool_name": "Read", "tool_id": "t1"},
        {"type": "tool_result", "tool_use_id": "t1"},
        {"type": "stream_delta", "delta": "Found the line."},
    ])
    assert text == "Opening the log.\n\nFound the line."


def test_unstreamed_turns_still_get_a_paragraph_break():
    """Whole-message turns carry tool_input and tool_result but no tool_use_start; they still get the break."""
    text = _run([
        {"type": "stream_delta", "delta": "Running the checks now."},
        {"type": "tool_input", "tool_id": "t1", "tool_name": "Bash", "input": {}},
        {"type": "tool_result", "tool_use_id": "t1", "content": "ok"},
        {"type": "stream_delta", "delta": "The checks are clean."},
    ])
    assert text == "Running the checks now.\n\nThe checks are clean."


def test_existing_whitespace_is_not_doubled():
    text = _run([
        {"type": "stream_delta", "delta": "One.\n"},
        {"type": "tool_use_start", "tool_name": "Read", "tool_id": "t1"},
        {"type": "stream_delta", "delta": "Two."},
    ])
    assert text == "One.\nTwo."


def test_reply_that_starts_after_a_tool_has_no_leading_break():
    text = _run([
        {"type": "tool_use_start", "tool_name": "Read", "tool_id": "t1"},
        {"type": "stream_delta", "delta": "Hello"},
        {"type": "stream_delta", "delta": " friend."},
    ])
    assert text == "Hello friend."


def test_deltas_inside_one_block_are_untouched():
    assert _run([
        {"type": "stream_delta", "delta": "Hel"},
        {"type": "stream_delta", "delta": "lo."},
    ]) == "Hello."
