"""Studio vocabulary: which words each studio option takes, read live from the studio's own code.

One tool, studio_vocabulary(about=""), answers "which words does this option take?" for every
studio tool with a closed set of words (looks, shapes, backdrops, verbs, transitions, grades,
moves, tidy actions...). With about= (a tool, an option, a word, or a topic like "transitions")
it gives just that part, and refuses with what it knows when nothing matches.

The lists are NEVER typed here. Each option names the module constant its tool really checks
against (OPTIONS below), and the words are read from it when asked, so a word added to the code
is in the answer next time. Only the short "does" lines are written by hand. A module or constant
that is not in this copy of the package (an optional add-on, say) is simply skipped.
Read-only: no file, no job, no network.
"""

from __future__ import annotations

import importlib
import inspect

# (tool, option, module, constant, where the option sits, what it does, default)
# `where` is blank for a tool argument, or says which options={} key / which words it belongs to.
# default None = read from the module function named like the tool, when there is one.
OPTIONS = [
    ("lyric_video_start", "look", "hyperframes", "LOOKS", "",
     "how the words sit: pills = each line on a soft pill low on the screen; kinetic = big centred words "
     "that arrive one by one", None),
    ("lyric_video_start", "colors", "hyperframes", "LYRIC_COLORS", "",
     "blank = the studio's own cream on teal; cover = colours from the song's cover art", None),
    ("lyric_video_start", "shape", "hyperframes", "SHAPES", "", "the frame's shape", None),
    ("lyric_video_start", "backdrop", "hyperframes", "BACKDROPS", "",
     "what moves behind the words, from the song's beats and loudness (blank = none)", None),
    ("lyric_video_start", "figure move", "figures", "FIGURE_MOVES", "figures=, in each figure's words",
     "how that figure moves to the beat", "bounce"),
    ("lyric_video_start", "figure place", "figures", "FIGURE_PLACES", "figures=, in each figure's words",
     "where it stands (center and middle also work)", "left, then right, then centre"),
    ("lyric_video_start", "figure size", "figures", "FIGURE_SIZES", "figures=, in each figure's words",
     "how tall, against the frame's height (never over the words)", "medium"),
    ("lyric_video_start", "alive clawd emotion", "clawd", "emotions",
     "figures=, after 'clawd alive ...' and a colon", "the live character's emotions in time order", None),
    ("lyric_video_start", "alive clawd dance", "clawd", "alive_moves", "figures=, after 'clawd alive'",
     "the live character's own drawn dance on the song's beats", "bounce"),
    ("music_video_assemble", "look", "hyperframes", "LOOKS", "", "how the lyrics sit over the shots", None),
    ("music_video_assemble", "shape", "hyperframes", "SHAPES", "", "the frame's shape", None),
    ("music_video_assemble", "backdrop", "hyperframes", "BACKDROPS", "",
     "what moves in the gaps between shots (blank = none)", None),
    ("music_video_assemble", "figure move", "figures", "FIGURE_MOVES", "figures=, in each figure's words",
     "how that figure moves to the beat", "bounce"),
    ("music_video_assemble", "figure place", "figures", "FIGURE_PLACES", "figures=, in each figure's words",
     "where it stands", "left, then right, then centre"),
    ("music_video_assemble", "figure size", "figures", "FIGURE_SIZES", "figures=, in each figure's words",
     "how tall, against the frame's height", "medium"),
    ("shot_map", "shots", "assemble", "SHOTS_WORDS", "",
     "beat_map = one block per beat of the beat map in the song's folder. Also takes a list of "
     "{name, start, end}, or blank for one block per section", None),
    ("film_look", "at", "hyperframes", "LOOK_AT_WORDS", "",
     "which frames. Also takes 'every 5' or seconds like '3, 6.5, 80'", None),
    ("picture_grade", "look", "palette", "GRADE_LOOKS", "",
     "a built-in grade, kept as a real .cube file (or give lut= instead)", None),
    ("video_cut", "verb", "cuts", "CUT_VERBS", "", "what the cut does", None),
    ("video_cut", "transition", "cuts", "CUT_TRANSITIONS", "options, with verb merge",
     "how one clip hands over to the next (blank = a straight cut)", ""),
    ("video_dress", "verb", "dress", "DRESS_VERBS", "",
     "what the dressing does (kenburns, noise and audio also work)", None),
    ("video_dress", "position", "dress", "TEXT_POSITIONS", "options, with verb text",
     "where the words sit (centre, middle and bottom-center also work)", "bottom"),
    ("video_dress", "mode", "dress", "GRAIN_MODES", "options, with verb grain",
     "film = brightness specks; digital = with a little colour speckle; color = strongly coloured specks",
     "film"),
    ("video_dress", "aspect", "dress", "RESIZE_ASPECTS", "options, with verb resize", "the new frame's shape",
     ""),
    ("video_dress", "quality", "dress", "RESIZE_QUALITIES", "options, with verb resize",
     "the frame's short side: 480, 720, 1080 or 2160 pixels (blank = as big as the video allows)", ""),
    ("video_dress", "fit", "dress", "RESIZE_FITS", "options, with verb resize",
     "cover = fill the frame and keep the middle (nothing stretched, no bars); contain = the whole "
     "picture, with bars", "cover"),
    ("video_dress", "format", "dress", "AUDIO_FORMATS", "options, with verb extract_audio",
     "the sound file's kind (aac is saved as .m4a)", "mp3"),
    ("video_dress", "move", "dress", "KEN_BURNS_MOVES", "options, with verb ken_burns",
     "how the camera drifts over the still", "in"),
    ("figure_clip", "move", "figures", "FIGURE_MOVES", "", "how the cut-out moves to the beat", None),
    ("figure_clip", "shape", "hyperframes", "SHAPES", "", "the clip's frame", None),
    ("clawd_clip", "acting emotion", "clawd", "emotions", "acting=, after the colon",
     "the emotions in time order, each after its time in the clip: 'bounce: happy, 0:03 surprised'", None),
    ("clawd_clip", "acting dance", "clawd", "alive_moves", "acting=, before the colon",
     "the dance on the beat", "bounce"),
    ("clawd_clip", "shape", "hyperframes", "SHAPES", "", "the clip's frame", None),
    ("shot_from_still", "move", "depth", "STILL_MOVES", "",
     "how the camera moves past the still", None),
    ("shot_from_still", "shape", "hyperframes", "SHAPES", "", "the clip's frame", None),
    ("shot_from_still", "focus", "depth", "FOCUS", "",
     "where the square or vertical crop sits. Also takes a number 0-1 across the picture", None),
    ("shots_from_beats", "moves", "depth", "STILL_MOVES", "",
     "one word for every beat, or pairs like '1 push_in, 6 orbit'", None),
    ("shots_from_beats", "shape", "hyperframes", "SHAPES", "", "the clips' frame", None),
    ("studio_tidy", "action", "tidy", "TIDY_ACTIONS", "", "list changes nothing; the others move your own things",
     None),
    ("studio_tidy", "to", "tidy", "FINISHED_TO", "with action file", "into the output folder's finished folder",
     None),
]

# Word-list constants in the studio modules that are NOT an option's words, and why.
NOT_WORDS = {
    "figures": {"MOVE_TILT": "how far each move rocks, the numbers behind FIGURE_MOVES",
                "_PLACE_SAY": "other spellings of the places"},
    "cuts": {"ENCODE": "ffmpeg arguments", "AUDIO_OUT": "ffmpeg arguments"},
    "dress": {"DRESS_OPTIONS": "the option names each verb takes (free values, listed in FREE_ARGS)",
              "STILL_EXT": "file types"},
    "beats": {"BEAT_EXT": "file types"},
    "tidy": {},
    "vocabulary": {"OPTIONS": "this table", "TOPICS": "this tool's topics", "FREE_ARGS": "this tool's list",
                   "NOT_WORDS": "this list"},
    "common": {"AUDIO_EXT": "file types", "VIDEO_EXT": "file types", "IMAGE_EXT": "file types"},
    "hyperframes": {"SHAPE_SIZES": "the pixels behind SHAPES", "PALETTE_KEYS": "colour keys inside a palette"},
    "palette": {"COVER_NAMES": "file names a cover picture may have", "LOOK_FORMULAS": "the code behind GRADE_LOOKS"},
    "depth": {"LOOPING_MOVES": "which of STILL_MOVES loop, not a choice",
              "GENTLE_ROTATION": "shots_from_beats' default moves, by beat number, not a choice"},
    "clawd": {},
}

# Tool arguments that take free values (paths, names, numbers, times), not a closed set of words.
FREE_ARGS = {
    "identity", "song", "title", "path", "name", "out_name", "made_for", "version", "credit", "lyrics",
    "lyrics_path", "background", "draft", "redo", "make", "shots", "what", "inputs", "options", "loudness",
    "image", "source", "lut", "strength", "who", "job_id", "limit", "wait_s", "query", "items",
    "older_than_days", "line", "start", "end", "note", "around", "figure", "figures", "pose", "picture",
    "seconds", "acting", "beat", "about", "project", "crf", "workers", "colors@music_video_assemble",
    # video_dress: its input, and the options that take numbers, times, a colour, a font or true/false
    "input", "text", "duration", "size", "color", "font", "shadow", "intensity", "static", "radius",
    "smoothness", "factor", "width", "height", "x", "y", "zoom", "fps",
}

# Plain topics someone might ask about, mapped to the option names they mean.
TOPICS = {"looks": {"look"}, "grades": {"look@picture_grade"}, "grading": {"look@picture_grade"},
          "transitions": {"transition"}, "verbs": {"verb", "action"}, "moves": {"move", "figure move"},
          "shapes": {"shape"}, "backdrops": {"backdrop"}, "colours": {"colors"}, "colors": {"colors"},
          "frames": {"at"}, "tidy": {"action@studio_tidy", "to@studio_tidy"},
          "cuts": {"verb@video_cut", "transition"},
          "dressing": {"verb@video_dress", "position", "mode", "aspect", "quality", "fit", "format",
                       "move@video_dress"},
          "positions": {"position"}, "grain": {"mode"}, "aspects": {"aspect"}, "resize": {"aspect", "quality", "fit"},
          "figures": {"move@figure_clip", "figure move", "figure place", "figure size"},
          "dances": {"move@figure_clip", "figure move", "acting dance", "alive clawd dance"},
          "clawd": {"acting emotion", "acting dance", "alive clawd emotion", "alive clawd dance"},
          "emotions": {"acting emotion", "alive clawd emotion"},
          "camera": {"move@shot_from_still", "moves@shots_from_beats", "focus", "move@video_dress"}}


def _module(name: str):
    try:
        return importlib.import_module(f"{__package__}.{name}")
    except ImportError:
        return None


def _words(module: str, constant: str) -> list[str] | None:
    mod = _module(module)
    if mod is None:
        return None
    value = getattr(mod, constant, None)
    if callable(value):
        try:
            value = value()
        except Exception:
            return None
    if not value:
        return None
    try:
        return [str(w) for w in (value.keys() if isinstance(value, dict) else value)]
    except TypeError:
        return None


_TOOL_HOMES = ("hyperframes", "assemble", "palette", "figures", "cuts", "dress", "tidy", "depth", "clawd", "songs",
               "beats")


def _func(entry):
    """The plain module function named like the tool (its defaults are the tool's), if there is one."""
    for name in _TOOL_HOMES:
        m = _module(name)
        if m is not None and callable(getattr(m, entry[0], None)):
            return getattr(m, entry[0])
    return None


def _wired(entry) -> bool:
    """An argument option counts once its tool's function really takes it."""
    if entry[4]:
        return True
    func = _func(entry)
    if func is None:
        return True
    try:
        return entry[1] in inspect.signature(func).parameters
    except (TypeError, ValueError):
        return True


def _default(entry):
    if entry[6] is not None:
        return entry[6]
    func = _func(entry)
    if func is None:
        return None
    try:
        param = inspect.signature(func).parameters.get(entry[1])
    except (TypeError, ValueError):
        return None
    if param is None or param.default is inspect.Parameter.empty:
        return None
    return param.default


def known() -> list[dict]:
    """Every option whose words exist in the code right now, as plain rows."""
    rows = []
    for entry in OPTIONS:
        tool, option, module, constant, where, does = entry[:6]
        words = _words(module, constant)
        if words is None or not _wired(entry):
            continue
        row = {"tool": tool, "option": option, "words": words, "does": does, "from": f"{module}.{constant}"}
        if where:
            row["in"] = where
        default = _default(entry)
        if default is not None:
            row["default"] = default
        rows.append(row)
    return rows


def _norm(text: str) -> str:
    return " ".join(str(text or "").strip().lower().replace("-", "_").split())


def _singular(word: str) -> str:
    return word[:-1] if word.endswith("s") and len(word) > 3 else word


def _matches(row: dict, ask: str) -> bool:
    option = row["option"]
    wants = TOPICS.get(ask, set()) | TOPICS.get(ask + "s", set())
    if option in wants or f"{option}@{row['tool']}" in wants:
        return True
    if ask in (row["tool"], _norm(option)) or _singular(ask) == _norm(option):
        return True
    return ask in {_norm(w) for w in row["words"] if w}


def _shape(rows: list[dict]) -> dict:
    tools: dict[str, dict] = {}
    for r in rows:
        opt = {k: r[k] for k in ("words", "default", "in", "does") if k in r}
        tools.setdefault(r["tool"], {})[r["option"]] = opt
    return tools


def studio_vocabulary(about: str = "") -> dict:
    """The words each studio option takes, from the code. Raises StudioRefused when `about` matches nothing."""
    from .common import StudioRefused
    rows = known()
    ask = _norm(about)
    if not ask:
        return {"tools": _shape(rows),
                "note": "Every list is read from the tool's own check, so it is what the tool takes today. "
                        "Words are read forgivingly (case and stray spaces don't matter); a word not listed "
                        "is refused. Ask about one tool, option or word with about=."}
    hit = [r for r in rows if _matches(r, ask) or _matches(r, ask.replace(" ", "_"))]
    if not hit:
        tools = sorted({r["tool"] for r in rows})
        options = sorted({r["option"] for r in rows})
        raise StudioRefused(f"I know no studio option called '{about}'. Ask about a tool ({', '.join(tools)}), "
                            f"an option ({', '.join(options)}), one of their words, or a topic "
                            f"({', '.join(sorted(TOPICS))}). Blank gives everything.")
    return {"about": about, "tools": _shape(hit)}


def register(mcp) -> None:
    import asyncio
    from .core_tools import refusing

    @mcp.tool(name="studio_vocabulary", annotations={"readOnlyHint": True})
    @refusing()
    async def studio_vocabulary_tool(identity: str = "", about: str = "") -> dict:
        """WHAT WORDS A STUDIO TOOL TAKES: the looks a lyric video can have, the shapes and backdrops,
        the verbs and transitions video_cut takes, the verbs, text positions, grain modes, shapes and
        Ken Burns moves video_dress takes, the figure moves, grades and tidy actions, each with its
        default.

        Words to reach for: what looks can a lyric video have, which transitions are there, what
        words does video_cut take, which verbs, what moves can a figure do, allowed values, options
        list, valid choices, the tool refused my word, studio vocabulary.
        about: a tool (video_cut), an option (transition), one of its words (kinetic), or a topic
          (looks, transitions, moves, shapes, backdrops, figures, camera, dressing). Blank gives
          everything.
        The lists are read from each tool's own check, so they are what it takes today; a word not
        listed is refused. Changes nothing, spends nothing.
        """
        return await asyncio.to_thread(studio_vocabulary, about)
