"""Studio vocabulary: which words each studio option takes, read live from the studio's own code."""

# ANAM GUIDE: STUDIO VOCABULARY (read-only)
# What: one tool, studio_vocabulary(about=""), that answers "which words does this option take?"
#   for every studio tool with a closed set of words (looks, studios, verbs, transitions, grades,
#   rooms, tidy actions...). With about= (a tool, an option, a word, or a plain topic like
#   "transitions") it gives just that part, and refuses with what it knows when nothing matches.
# Why: a companion should not have to guess or read a docstring to learn which words an option accepts.
# The lists are NEVER typed here. Each option names the module constant its tool really checks
#   against (OPTIONS below), and the words are read from it at call time, so a word added to the
#   code is in the answer the next time it is asked. Only the short "does" lines are written by
#   hand. SHAPES and BACKDROPS (studio_hands) are read with getattr: they show up once they exist.
# Read-only: it writes no file, starts no job and calls no network. It only imports the studio
#   modules and reads their constants and their function defaults.
# Guard: tests/test_studio_vocabulary.py checks that every listed word passes that tool's own
#   check and an unlisted word is refused, and that every word-list constant and every studio
#   wrapper argument is either known here or named in NOT_WORDS / FREE_ARGS below.

from __future__ import annotations

import importlib
import inspect

# (tool, option, module, constant, where the option sits, what it does, function whose default it is)
# `where` is blank for a tool argument, or says which options={} key and verb it belongs to.
OPTIONS = [
    ("lyric_video_start", "look", "studio_hands", "LOOKS", "",
     "how the words sit: pills = each line on a soft pill low on the screen; kinetic = big centred words "
     "that arrive one by one", ("studio_hands", "lyric_video_plan")),
    ("lyric_video_start", "studio", "studio_hands", "LYRIC_STUDIOS", "",
     "which studio renders it (hyperframes is faster)", ("studio_hands", "lyric_video_plan")),
    ("lyric_video_start", "colors", "studio_hands", "LYRIC_COLORS", "",
     "blank = the default cream on teal; cover = colours from the song's cover art", ("studio_hands", "lyric_video_plan")),
    ("lyric_video_start", "shape", "studio_hands", "SHAPES", "",
     "the frame's shape (square and vertical are HyperFrames only)", ("studio_hands", "lyric_video_plan")),
    ("lyric_video_start", "backdrop", "studio_hands", "BACKDROPS", "",
     "what moves behind the words, HyperFrames only (blank = none)", ("studio_hands", "lyric_video_plan")),
    ("shot_map", "shots", "studio_picture", "SHOTS_WORDS", "",
     "beat_map = one block per beat of the owner's own beat map in the song's folder. Also takes a list of "
     "{name, start, end}, or blank for one block per section", ("studio_picture", "shot_map")),
    ("music_video_assemble", "look", "studio_hands", "LOOKS", "", "how the lyrics sit over the shots",
     ("studio_picture", "music_video_assemble")),
    ("music_video_assemble", "shape", "studio_hands", "SHAPES", "", "the frame's shape",
     ("studio_picture", "music_video_assemble")),
    ("music_video_assemble", "backdrop", "studio_hands", "BACKDROPS", "",
     "what moves in the gaps between shots (blank = none)", ("studio_picture", "music_video_assemble")),
    ("film_render_start", "studio", "film_door", "STUDIOS", "", "which studio renders the composition or project",
     ("film_door", "plan")),
    ("film_look", "at", "studio_hands", "LOOK_AT_WORDS", "",
     "which frames: beats/lines = just after each line arrives. Also takes 'every 5' or seconds like '3, 6.5, 80'",
     ("studio_hands", "film_look")),
    ("video_cut", "verb", "studio_hands", "CUT_VERBS", "", "what the cut does", None),
    ("video_cut", "transition", "studio_hands", "CUT_TRANSITIONS", "options, with verb merge",
     "how one clip hands over to the next (blank = a straight cut)", None),
    # video_dress's words are read from studio_dress, where the tool checks them.
    ("video_dress", "verb", "studio_dress", "DRESS_VERBS", "", "the finishing move", None),
    ("video_dress", "position", "studio_dress", "POSITIONS", "options, with verb text",
     "where the words sit (top, bottom, middle, left, right also work)", None, "bottom-center"),
    ("video_dress", "move", "studio_dress", "KEN_BURNS_MOVES", "options, with verb ken_burns",
     "which way the still moves", None, "in"),
    ("video_dress", "mode", "studio_dress", "GRAIN_MODES", "options, with verb grain",
     "film = brightness specks; digital = with a little colour speckle; color = strongly coloured specks",
     None, "film"),
    ("video_dress", "aspect", "studio_dress", "RESIZE_ASPECTS", "options, with verb resize", "the new shape", None),
    ("video_dress", "quality", "studio_dress", "RESIZE_QUALITIES", "options, with verb resize",
     "the frame's short side: 480, 720, 1080 or 2160", None),
    ("video_dress", "fit", "studio_dress", "RESIZE_FITS", "options, with verb resize",
     "cover = fill the frame and keep the middle; contain = the whole picture with bars. Never stretched",
     None, "cover"),
    ("video_dress", "format", "studio_dress", "AUDIO_FORMATS", "options, with verb extract_audio",
     "the sound file it makes", None, "mp3"),
    ("picture_grade", "look", "studio_picture", "LOOK_NAMES", "",
     "a house grade, kept as a real .cube file (or give lut= instead)", None),
    ("picture_finish", "do", "studio_hands", "FINISH_DOES", "", "what happens to the picture", None),
    ("picture_finish", "page", "studio_hands", "SHEET_PAGES", "options, with do sticker_sheet", "the paper size",
     None, "letter"),
    ("print_make", "kind", "studio_hands", "PRINT_KINDS", "",
     "book = print-ready PDFs from our .html/.md; comic = words lettered onto a page", None),
    ("words_check", "kind", "studio_hands", "WORDS_NEXT_STEP", "",
     "scan = syllables and stress; ends = rhyme scheme; rhyme = two words; say = what Suno may mispronounce",
     ("studio_hands", "words_check")),
    ("media_save", "kind", "studio_hands", "SAVE_KINDS", "", "insist on one kind (blank = whatever the file is)", None),
    ("media_save", "url host", "studio_hands", "SAVE_HOSTS", "",
     "the only hosts it fetches from, plus this server's own public address", None),
    ("studio_publish", "to", "studio_hands", "PUBLISH_TO_OWNER", "",
     "these send it to the owner's DMs; a Discord channel id sends it there; blank just gives the link", None),
    ("script_make", "to", "studio_sound", "SCRIPT_TO", "", "pdf/html = screenplay pages; lines = a table read's parts",
     ("studio_sound", "script_make")),
    ("script_make", "cast voice", "studio_sound", "WORKER_VOICES", "cast={CHARACTER: voice}",
     "voice names the ElevenLabs worker knows, or a raw voice_id. Checked by the worker when it speaks, "
     "not here", None),
    ("drama_mix", "room", "studio_sound", "ROOMS", "options", "reverb on the voices", ("studio_sound", "mix_options")),
    ("drama_mix", "duck", "studio_sound", "DUCKS", "options", "how far the bed dips under a line (about 6, 9, 13 dB)",
     ("studio_sound", "mix_options")),
    ("drama_mix", "format", "studio_sound", "FORMATS", "options", "the file it makes", ("studio_sound", "mix_options")),
    ("studio_tidy", "action", "studio_tidy", "TIDY_ACTIONS", "", "list changes nothing; the others move your own things",
     ("studio_tidy", "studio_tidy")),
    ("studio_tidy", "to", "studio_tidy", "FINISHED_TO", "with action file",
     "into finished_music_videos. Also takes 'song:<Title>' for one of the owner's existing song folders", None),
    ("figure_clip", "move", "studio_figures", "FIGURE_MOVES", "", "how the cut-out moves to the beat",
     ("studio_figures", "figure_clip")),
    ("figure_clip", "shape", "studio_hands", "SHAPES", "", "the clip's frame", ("studio_figures", "figure_clip")),
    ("lyric_video_start", "figure move", "studio_figures", "FIGURE_MOVES", "figures=, in each figure's words",
     "how that figure moves to the beat", None, "bounce"),
    ("lyric_video_start", "figure place", "studio_figures", "FIGURE_PLACES", "figures=, in each figure's words",
     "where it stands (center and middle also work)", None, "left, then right, then centre"),
    ("lyric_video_start", "figure size", "studio_figures", "FIGURE_SIZES", "figures=, in each figure's words",
     "how tall, against the frame's height (never over the words)", None, "medium"),
    ("music_video_assemble", "figure move", "studio_figures", "FIGURE_MOVES", "figures=, in each figure's words",
     "how that figure moves to the beat", None, "bounce"),
    ("music_video_assemble", "figure place", "studio_figures", "FIGURE_PLACES", "figures=, in each figure's words",
     "where it stands", None, "left, then right, then centre"),
    ("music_video_assemble", "figure size", "studio_figures", "FIGURE_SIZES", "figures=, in each figure's words",
     "how tall, against the frame's height", None, "medium"),
    # Clawd alive (studio_clawd): the kit's own emotions and dances, read from its source.
    ("clawd_clip", "acting emotion", "studio_clawd", "CLAWD_EMOTIONS", "acting=, after the colon",
     "its emotions in time order, each after its time in the clip: 'sway: thinking, 0:05 sleepy'", None, "neutral"),
    ("clawd_clip", "acting dance", "studio_clawd", "ALIVE_MOVES", "acting=, before the colon",
     "its dance on the beat (dance = mix, a new one every two bars; still = idle)", None, "bounce"),
    ("clawd_clip", "shape", "studio_hands", "SHAPES", "", "the clip's frame", ("studio_clawd", "clawd_clip")),
    ("lyric_video_start", "alive clawd emotion", "studio_clawd", "CLAWD_EMOTIONS",
     "figures=, after 'clawd alive ...' and a colon", "its emotions in time order: 'proud, 0:22 excited'", None,
     "the pose's own (clawd-happy -> happy)"),
    ("lyric_video_start", "alive clawd dance", "studio_clawd", "ALIVE_MOVES", "figures=, after 'clawd alive'",
     "its own drawn dance on the song's beats", None, "bounce"),
    # A still into a camera shot (studio_depth, DepthFlow).
    ("shot_from_still", "move", "studio_depth", "STILL_MOVES", "",
     "how the camera moves past the still (orbit and breathe loop seamlessly)", ("studio_depth", "shot_from_still")),
    ("shot_from_still", "shape", "studio_hands", "SHAPES", "", "the clip's frame", ("studio_depth", "shot_from_still")),
    ("shot_from_still", "focus", "studio_depth", "FOCUS", "",
     "where the square or vertical crop sits. Also takes a number 0-1 across the picture (0.6). With "
     "move travel: two of these words as a from-to pair ('left to right', 'top left to bottom right')", None,
     "centre (travel: left to right)"),
    ("shots_from_beats", "moves", "studio_depth", "STILL_MOVES", "",
     "one word for every beat, or pairs like '1 push_in, 6 orbit' (beats not named get the rotation)", None,
     "a gentle rotation by beat number: push_in, slide_right, pull_back, slide_left, breathe"),
    ("shots_from_beats", "shape", "studio_hands", "SHAPES", "", "the clips' frame",
     ("studio_depth", "shots_from_beats")),
]

# Options whose word is checked by something outside this app: listed, but the studio tool lets any
# name of the right shape through.
CHECKED_ELSEWHERE = {("script_make", "cast voice")}

# Word-list constants in the studio modules that are NOT an option's words, and why.
NOT_WORDS = {
    "studio_hands": {
        "AUDIO_EXT": "file types", "VIDEO_EXT": "file types", "IMAGE_EXT": "file types", "NOTE_EXT": "file types",
        "READ_EXT": "file types", "LYRICS_EXT": "file types", "SIDECAR_NAMES": "lyric file name patterns",
        "PALETTE_KEYS": "colour keys inside a palette, not a choice", "NOT_SONG_FOLDERS": "folder names skipped",
        "SAVE_NEXT_STEP": "replies", "SHAPE_SIZES": "the pixels behind SHAPES",
    },
    "studio_picture": {"STILL_EXT": "file types", "HOUSE_COLORS": "the default palette, not a choice",
                       "LOOK_FORMULAS": "the code behind LOOK_NAMES (the guard test keeps them equal)"},
    "studio_sound": {"SCRIPT_EXT": "file types", "OPTION_KEYS": "drama_mix's option names, not words",
                     "CAST_VALUES": "a sentence"},
    "studio_tidy": {"LYRIC_SUFFIXES": "file types", "SONG_REF_SUBFOLDERS": "folder names", "GROUPS": "list headings"},
    "studio_beats": {"BEAT_EXT": "file types"},
    "studio_figures": {"FIGURE_PEOPLE": "the people the closet knows by name; who also takes a character's "
                                        "plain name (clawd), so it is open",
                       "MOVE_TILT": "how far each move rocks, the numbers behind FIGURE_MOVES"},
    "film_door": {},
    "studio_clawd": {"CLAWD_STYLES": "the kit's dance names as it spells them; ALIVE_MOVES (listed) holds them all "
                                     "plus dance and still"},
    "studio_dress": {"DRESS_OPTIONS": "video_dress's option names per verb, not words (each is sorted below: "
                                      "worded in OPTIONS or free in FREE_ARGS as name@video_dress)"},
    "studio_depth": {"STILL_EXT": "file types", "LOOPING_MOVES": "which of STILL_MOVES loop, not a choice",
                     "GENTLE_ROTATION": "shots_from_beats' default moves, by beat number, not a choice"},
}

# Studio wrapper arguments that take free values (paths, names, numbers), not a closed set of words.
FREE_ARGS = {
    "identity", "song", "title", "path", "paths", "url", "name", "out_name", "made_for", "version", "credit",
    "lyrics", "lyrics_path", "background", "draft", "redo", "make", "shots", "spend_ok", "which", "what",
    "inputs", "options", "loudness", "caption", "remember", "transcript", "images", "source", "text", "image",
    "who", "anchors", "faces", "take_json", "only", "composition", "props_path", "scale", "crf", "concurrency",
    "frames", "job_id", "limit", "wait_s", "query", "lut", "strength", "input", "voices", "bed", "max_pause_s",
    "items", "older_than_days", "append", "find", "replace", "create", "strip_html", "start_line", "lines",
    "max_chars", "cast",
    "line", "start", "end", "note", "around",     # song_lines / song_line_set: a number, times, a note
    # music_video_assemble's colors is "", "house", "cover" or any picture's path: open, so not listed.
    "colors@music_video_assemble",
    "colors@picture_palette",                    # a count, 2-12
    "about",                                     # this tool's own question
    # The figure closet: a figure's name from the closet, a pose name, a picture's path, a length,
    # and figures= (a few words each, whose move/place/size words are listed above).
    "figure", "figures", "pose", "picture", "seconds",
    "acting",                                    # clawd_clip: Clawd's dance and emotions in a few words (listed above)
    "beat",                                      # shot_from_still: a beat's number in the beat map
    # video_dress's options={} that take numbers, times, a colour, a font path or true/false
    # (tests/test_studio_dress.py holds every name in studio_dress.DRESS_OPTIONS to this or OPTIONS).
    "intensity@video_dress", "radius@video_dress", "smoothness@video_dress", "factor@video_dress",
    "width@video_dress", "height@video_dress", "x@video_dress", "y@video_dress", "duration@video_dress",
    "size@video_dress", "color@video_dress", "font@video_dress", "shadow@video_dress", "static@video_dress",
    "zoom@video_dress", "fps@video_dress", "seconds@video_dress", "text@video_dress", "start@video_dress",
    "end@video_dress",
}


def _module(name: str):
    return importlib.import_module(f"services.{name}")


def _words(module: str, constant: str) -> list[str] | None:
    value = getattr(_module(module), constant, None)
    if value is None:
        return None
    return [str(w) for w in (value.keys() if isinstance(value, dict) else value)]


def _func(entry):
    fn = entry[6]
    return getattr(_module(fn[0]), fn[1], None) if fn else None


def _wired(entry) -> bool:
    """An argument option counts once its tool's function really takes it (SHAPES can exist before
    music_video_assemble has a shape argument)."""
    func = _func(entry)
    if entry[4] or func is None or entry[6][1] == "mix_options":
        return True
    return entry[1] in inspect.signature(func).parameters


def _default(entry) -> str | None:
    option = entry[1]
    if len(entry) > 7:
        return entry[7]
    func = _func(entry)
    if func is None:
        return None
    if entry[6][1] == "mix_options":                  # its defaults come out of an empty call
        return func({}, False).get(option)
    param = inspect.signature(func).parameters.get(option)
    if param is None or param.default is inspect.Parameter.empty:
        return None
    return param.default


def known() -> list[dict]:
    """Every option whose words exist in the code right now, as plain rows."""
    rows = []
    for entry in OPTIONS:
        tool, option, module, constant, where, does = entry[:6]
        words = _words(module, constant)
        if words is None or not _wired(entry):         # SHAPES / BACKDROPS before they are built
            continue
        row = {"tool": tool, "option": option, "words": words, "does": does,
               "from": f"{module}.{constant}"}
        if where:
            row["in"] = where
        default = _default(entry)
        if default is not None:
            row["default"] = default
        if (tool, option) in CHECKED_ELSEWHERE:
            row["checked"] = "elsewhere"
        rows.append(row)
    return rows


# Plain topics a companion might ask about, mapped to the option names they mean.
TOPICS = {"looks": {"look"}, "grades": {"look@picture_grade"}, "grading": {"look@picture_grade"},
          "transitions": {"transition"}, "verbs": {"verb", "do", "action", "kind"},
          "studios": {"studio"}, "rooms": {"room"}, "reverb": {"room"}, "voices": {"cast voice"},
          "hosts": {"url host"}, "links": {"url host"}, "positions": {"position"}, "moves": {"move"},
          "grain": {"mode@video_dress"}, "dressing": {"verb@video_dress"}, "aspects": {"aspect"}, "shapes": {"shape", "aspect"},
          "backdrops": {"backdrop"}, "formats": {"format"}, "pages": {"page"}, "colours": {"colors"},
          "colors": {"colors"}, "frames": {"at"}, "tidy": {"action@studio_tidy", "to@studio_tidy"},
          "cuts": {"verb@video_cut", "transition"},
          "figures": {"move@figure_clip", "figure move", "figure place", "figure size"},
          "dances": {"move@figure_clip", "figure move", "acting dance", "alive clawd dance"},
          "clawd": {"acting emotion", "acting dance", "alive clawd emotion", "alive clawd dance"},
          "emotions": {"acting emotion", "alive clawd emotion"}, "alive": {"alive clawd emotion", "alive clawd dance"},
          "camera": {"move@shot_from_still", "moves@shots_from_beats", "focus"}}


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
        opt = {k: r[k] for k in ("words", "default", "in", "does", "checked") if k in r}
        tools.setdefault(r["tool"], {})[r["option"]] = opt
    return tools


def studio_vocabulary(about: str = "") -> dict:
    """The words each studio option takes, from the code. Raises ValueError when `about` matches nothing."""
    rows = known()
    ask = _norm(about)
    if not ask:
        return {"tools": _shape(rows),
                "note": "Every list is read from the tool's own check, so it is what the tool takes today. "
                        "A word not listed is refused. Ask about one tool, option or word with about=."}
    hit = [r for r in rows if _matches(r, ask) or _matches(r, ask.replace(" ", "_"))]
    if not hit:
        tools = sorted({r["tool"] for r in rows})
        options = sorted({r["option"] for r in rows})
        raise ValueError(f"I know no studio option called '{about}'. Ask about a tool ({', '.join(tools)}), "
                         f"an option ({', '.join(options)}), one of their words, or a topic "
                         f"({', '.join(sorted(TOPICS))}). Blank gives everything.")
    return {"about": about, "tools": _shape(hit)}


def register(mcp) -> None:
    """Called by scripts/anam_context_mcp.py. identity comes first; the gateway fills it."""

    @mcp.tool(name="studio_vocabulary", annotations={"readOnlyHint": True})
    async def studio_vocabulary_tool(identity: str = "", about: str = "") -> dict:
        """WHAT WORDS A STUDIO TOOL TAKES: the looks a lyric video can have, the verbs video_cut and
        video_dress take, the transitions, grades, shapes and mix rooms, each with its default.

        Words we reach for: allowed values, valid options, list the looks, which transitions exist,
        video_cut verbs, video_dress verbs, colour grades, mix rooms, render studios, what does
        look accept, enum, choices for an argument, studio vocabulary.
        about: a tool (video_dress), an option (transition), one of its words (kinetic), or a
          topic (looks, transitions, grades, verbs, rooms). Blank gives every studio tool.
        The lists are read from each tool's own check, so they are what it takes today; a word
        not listed is refused. Changes nothing, spends nothing.
        """
        return studio_vocabulary(about)
