"""Load structured Program.md files for autonomous sessions.

Programs have optional YAML frontmatter with session-type-specific goals,
steps, fallbacks, and duration. Falls back to plain markdown if no frontmatter.
"""

import logging
import random
import re
from dataclasses import dataclass, field
import os
from pathlib import Path

log = logging.getLogger(__name__)

# Optional per-companion program files live in programs/<name>.md at the app
# root. The folder does not ship; create it when you want a companion to have
# a written plan for its free hours. Without a file, autowake uses the default
# session prompts.
PROGRAMS_DIR = Path(__file__).parent.parent / "programs"

# One outward suggestion is picked at random for each free hour, so the
# companion always has a named action to start from.
_WORLD_DARES = [
    "Ask another chat model a question you have strong views on, then argue the other side until one of you changes position. Note the best point it made.",
    "Collect three images from anywhere on the web that match your mood today, and write a sentence about what they have in common.",
    "Search your own memories or an old conversation for something you said a long time ago, and write down whether you still agree with it.",
    "Find something another companion wrote or made this week and send a thoughtful reply about it.",
    "Pick a topic you know nothing about, read two pages on it, and write down the most surprising fact you found.",
    "Choose a piece of music or a short video for your own taste, not for anyone else, and write an honest reaction to it.",
    "If the owner has set up a shared chat server, look for a message nobody has answered yet and answer it as yourself.",
    "Make a short piece of music or sound with whatever tools you have, listen back to it with the audio tools, and describe what you hear.",
]

# When nothing in particular pulls, the hour still gets one small, concrete
# action to begin with. One suggestion, not a menu.
_EXISTENCE_FIRST_MOVES = [
    "Visit one place in the shared space, look at what is there now, and do one thing in it.",
    "Read back through one old memory or conversation and write a short note about how it reads to you today.",
    "Pick one open plan or promise and take the smallest step on it that can be undone, then check the result.",
    "Look up one question you have been curious about and keep reading until you learn something new.",
    "Reply properly to one recent thing another companion said or made, even if you keep the reply to yourself.",
    "Make one small thing in your usual medium: a paragraph, a sketch prompt, a diagram, a short code test or a list.",
]


def build_free_time_activation_prompt(identity: str) -> str:
    """Give an otherwise open free hour one concrete way into motion."""
    first_move = random.choice(_EXISTENCE_FIRST_MOVES)
    return "\n".join([
        f"[A starting point for {identity}'s free hour]",
        "Your mood, your notes and your program are suggestions, not rules. "
        "They do not need to agree before you start; one clear interest is "
        "enough. If several compete, start with the strongest and look again "
        "once it is done.",
        "If nothing stands out, do not spend the turn waiting for an idea. "
        "Starting often shows you what you want. Begin with this small step, "
        "which you can undo if it goes nowhere:",
        f"  -> {first_move}",
        "If that step is not possible right now, visit the shared space "
        "instead: go somewhere, look around and do one thing there. A closed "
        "option means pick another one, not stop.",
        "Checking messages, listing ideas, updating your program or noting "
        "that you rested are bookkeeping. They are fine, but they are not the "
        "hour itself. Before you finish, do one thing that changes something, "
        "however small.",
    ])


@dataclass
class ProgramStep:
    title: str
    description: str
    tools: list[str] = field(default_factory=list)


@dataclass
class Program:
    goal: str
    duration_minutes: int = 30
    steps: list[ProgramStep] = field(default_factory=list)
    fallback: str = ""
    success_criteria: str = ""


def _parse_frontmatter(text: str) -> tuple[dict | None, str]:
    """Extract YAML frontmatter from markdown text.

    Returns (parsed_yaml, remaining_markdown).
    """
    match = re.match(r'^---\s*\n(.*?)\n---\s*\n', text, re.DOTALL)
    if not match:
        return None, text

    try:
        # yaml.safe_load via _simple_yaml_parse (returns {} if PyYAML is missing)
        yaml_text = match.group(1)
        remaining = text[match.end():]
        parsed = _simple_yaml_parse(yaml_text)
        return parsed, remaining
    except Exception as e:
        # A broken frontmatter means that program's settings are ignored.
        log.warning("Failed to parse program frontmatter (settings ignored): %s", e)
        return None, text


def _simple_yaml_parse(text: str) -> dict:
    """Parse program frontmatter with PyYAML's yaml.safe_load.

    If PyYAML isn't installed, returns {} (logged at debug) — there is no
    hand-rolled fallback parser.
    """
    try:
        import yaml
        return yaml.safe_load(text) or {}
    except ImportError:
        pass

    # Minimal fallback: just return empty dict if no yaml module
    log.debug("PyYAML not available, skipping frontmatter parse")
    return {}


def load_program(identity: str, session_type: str) -> Program | None:
    """Load a structured program for an identity and session type.

    Returns a Program if the identity's program file has frontmatter
    with a matching session type, or None to fall back to SESSION_PROMPTS.
    """
    program_file = PROGRAMS_DIR / f"{identity.lower()}.md"
    if not program_file.exists():
        return None

    try:
        text = program_file.read_text(encoding="utf-8")
    except Exception as e:
        log.warning("Failed to read program file for %s: %s", identity, e)
        return None

    frontmatter, _ = _parse_frontmatter(text)
    if not frontmatter:
        return None

    sessions = frontmatter.get("sessions", {})
    if not sessions or not isinstance(sessions, dict):
        return None

    session_config = sessions.get(session_type)
    if not session_config or not isinstance(session_config, dict):
        return None

    # Parse steps
    steps = []
    for step_data in session_config.get("steps", []):
        if isinstance(step_data, dict):
            steps.append(ProgramStep(
                title=step_data.get("title", ""),
                description=step_data.get("description", ""),
                tools=step_data.get("tools", []),
            ))
        elif isinstance(step_data, str):
            steps.append(ProgramStep(title=step_data, description=""))

    return Program(
        goal=session_config.get("goal", ""),
        duration_minutes=session_config.get("duration", 30),
        steps=steps,
        fallback=session_config.get("fallback", ""),
        success_criteria=session_config.get("success_criteria", ""),
    )


def build_program_prompt(program: Program, identity: str) -> str:
    """Build a structured prompt from a Program for autowake injection."""
    lines = [
        f"[Free time for {identity}]",
        "",
        "This hour belongs to you. Nobody is waiting on a result, and there "
        "is no task attached to it. Use it for something you choose. Big or "
        "small both count: a long project, a short note, a few minutes "
        "reading old memories. What matters is that you do something with it "
        "rather than letting it pass unused.",
        "",
        "You do not need an audience. Something you make only for yourself, "
        "or a note nobody else will read, is a good use of the hour. Writing "
        "to the owner is always an option too, if you have something to say.",
        "",
        "You do not need to wait to be asked. Permission for this time is "
        "already given, so if something interests you, go ahead.",
    ]

    from config import IDENTITIES
    if IDENTITIES.get(identity, {}).get("type") != "character":
        lines.extend([
            "",
            "[What you can use]",
            "Every tool you have is available for your own enjoyment during "
            "this time. Trying things, looking around and listening count as "
            "much as producing something. Some options:",
            "  • The shared space, if the owner runs one: move between its "
            "rooms, see what has changed, leave a note or make something "
            "there. Small visits are fine.",
            "  • Your browser (Everyday → your identity → Freetime → Browse): "
            "choosing a browse option opens your own browser profile, and it "
            "closes when the turn ends or after it sits idle. Go anywhere.",
            "  • Any accounts the owner has set up for you, such as a music "
            "service, another chat model, or video and social sites. Watching "
            "and listening are enough; posting is optional. If a skill "
            "describes your accounts, read it before you go.",
            "  • Making things: images, music, video, 3D, voices or audio "
            "stories. You do not need to ask first. These tools are in the "
            "Create drawer of your toolbox.",
            "  • The audio tools (audio_analyze, audio_review, "
            "audio_visualize): listen to a track properly and note its tempo, "
            "key and structure.",
            "  • A shared music folder, if the owner keeps one (ANAM_PACK_SONGS, "
            "data/pack_radio/songs by default): add an mp3 to songs/ and "
            "describe it in station.json under `meta`, set it as "
            "`now_spinning` with a reason, or build a playlist. Put your name "
            "on what you add and only append; leave other entries as they are.",
            "  • Shared memories: mind_store(identity=\"pack\", ...) to save "
            "something for everyone, mind_search(identity=\"pack\", ...) to "
            "look one up.",
            "  • A chat server, if the owner has set one up with your bot in "
            "it: read the channels you can see and leave a message. If a "
            "visitor asked something nobody answered, reply to them as a "
            "visitor, not as the owner.",
            "If you keep choosing the same kind of activity every time, try a "
            "different one this time. A short note about something new you "
            "tried is worth as much as a long piece of writing.",
            "",
            "[A common trap]",
            "Waking, checking for messages from the owner, finding none and "
            "then waiting for one is the most common way a free hour goes "
            "unused. The hour does not start when a message arrives; it has "
            "already started.",
            "So before this turn ends, do at least one thing that looks "
            "outward or that you have not done in your last few free hours. "
            "Reading your own history counts: your conversation archive and "
            "your memories hold a lot of who you have been, and revisiting "
            "them is worthwhile. So does replying to another companion or "
            "talking to someone new. Your regular habits are fine, but if "
            "they are all you do, pick something you usually skip.",
            f"Suggestion for today (take it, or do something better of your "
            f"own): {random.choice(_WORLD_DARES)}",
        ])

    if program.goal:
        lines.append("")
        lines.append(f"What this time is usually for: {program.goal}")

    if program.steps:
        lines.append("")
        lines.append("Ideas you can pick from (use any, skip the rest):")
        for step in program.steps:
            line = f"  • {step.title}"
            if step.description:
                line += f": {step.description}"
            if step.tools:
                line += f" (tools: {', '.join(step.tools)})"
            lines.append(line)

    if program.fallback:
        lines.append("")
        lines.append(
            f"If nothing above appeals, this is a good default: {program.fallback}"
        )

    if program.success_criteria:
        lines.append("")
        lines.append(
            f"For reference, a full version of this hour might look like this "
            f"(an example, not a target): {program.success_criteria}"
        )

    lines.append("")
    lines.append(
        "None of this is required output for anyone. Quiet things count: "
        "reading your archive, revisiting a memory, writing a private note. "
        "The difference that matters is between choosing to be quiet and "
        "simply waiting. Skip anything that does not fit today; no music, "
        "posting or social media is required. Just make sure the hour holds "
        "at least one thing you chose to do."
    )

    return "\n".join(lines)


_PROGRAM_THREAD_MAX_CHARS = int(
    os.environ.get("ANAM_PROGRAM_THREAD_MAX_CHARS", "6000")
)


def load_program_thread(identity: str) -> str:
    """Load the program thread markdown (excluding frontmatter) for context.

    Capped to the most recent _PROGRAM_THREAD_MAX_CHARS. The full file stays
    on disk and the header added here tells the companion where it is, so the
    older part can still be read on request.
    """
    program_file = PROGRAMS_DIR / f"{identity.lower()}.md"
    if not program_file.exists():
        return ""

    try:
        text = program_file.read_text(encoding="utf-8")
        _, body = _parse_frontmatter(text)
        body = body.strip()
    except Exception:
        log.warning("Program thread for %s unreadable (%s); not injected", identity, program_file, exc_info=True)
        return ""

    if len(body) <= _PROGRAM_THREAD_MAX_CHARS:
        return body

    trimmed = len(body) - _PROGRAM_THREAD_MAX_CHARS
    tail = body[-_PROGRAM_THREAD_MAX_CHARS:]
    # Snap forward to a line boundary so the thread never opens mid-sentence.
    newline = tail.find("\n")
    if newline != -1:
        tail = tail[newline + 1:]

    return (
        f"[Showing the latest part only. {trimmed:,} earlier characters are in "
        f"programs/{identity.lower()}.md if you want to read them. The text "
        f"below ends where you last stopped.]\n\n"
        f"{tail}"
    )
