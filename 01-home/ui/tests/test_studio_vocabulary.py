"""Studio vocabulary: the words each studio option takes, held to the tools' own checks."""

import asyncio
import json
import pathlib
import socket
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from services import film_door
from services import studio_hands as hands
from services import studio_picture as pic
from services import studio_sound as sound
from services import studio_tidy as tidy
from services import studio_vocabulary as vocab

ROOT = Path(__file__).resolve().parents[1]
UNLISTED = "zz-not-a-word"


class Past(Exception):
    """The word got past the option's own check and reached the next step (stubbed here)."""


def _past(*args, **kwargs):
    raise Past()


@pytest.fixture
def studio(tmp_path):
    with patch.object(hands, "WORK", tmp_path / "work"), patch.object(hands, "_read_roots", lambda: [tmp_path]):
        yield tmp_path


# ── one probe per option: run the tool's own check on `word`, stubbing whatever comes after it ──

def _lyric(tmp, option, word):
    with patch.object(hands, "_resolve_song", _past):
        hands.lyric_video_plan("claude", "song", "Title", **{option: word})


def _assemble(tmp, option, word):
    with patch.object(hands, "_resolve_song", _past):
        pic.music_video_assemble("claude", "song", "Title", [], _check=lambda p: None, **{option: word})


def _shot_map_shots(tmp, option, word):
    with patch.object(pic, "_timed_cache", _past):
        pic.shot_map("claude", "song", shots=word)


def _video_cut(tmp, word):
    with patch.object(hands, "_readable", _past), patch.object(hands, "_unused", _past):
        hands.video_cut("claude", word, [str(tmp)])


_DRESS_PROBE = {"seconds": 4.0, "has_audio": True, "has_video": True, "width": 1280, "height": 720, "fps": 30.0}


def _dress(verb, extra=None):
    # video_dress's verbs live in studio_dress; the probe is a stand-in clip, so no ffprobe runs.
    def probe(tmp, option, word):
        from services import studio_dress as dress
        with patch.object(dress, "has_filter", lambda name: True), patch.object(dress, "text_plan", _past):
            dress.dress_command(verb, Path("in.png" if verb == "ken_burns" else "in.mp4"),
                                {**(extra or {}), option: word}, Path("out.mp4"), dict(_DRESS_PROBE), tmp)
    return probe


def _dress_position(tmp, option, word):
    from services import studio_dress as dress
    dress._position(word)


def _video_dress(tmp, word):
    from services import studio_dress as dress
    with patch.object(hands, "_readable", _past):
        dress.video_dress("claude", word, "in.mp4")


def _grade(tmp, word):
    with patch.object(pic, "LUTS", tmp / "luts"):
        pic.look_cube(word)


def _finish_do(tmp, word):
    with patch.object(hands, "_readable", _past):
        hands.picture_finish("claude", ["a.png"], word)


def _finish_page(tmp, word):
    with patch.object(hands, "_readable", lambda p, what="": Path(p)), patch.object(hands, "_script", _past):
        hands.picture_finish("claude", ["a.png", "b.png"], "sticker_sheet", {"page": word})


def _print_kind(tmp, word):
    source = "zine.json" if word == "comic" else "zine.html"
    with patch.object(hands, "_readable", lambda p, what="": Path(p)), patch.object(hands, "_script", _past):
        hands.print_make("claude", word, source)


def _words_kind(tmp, word):
    with patch.object(hands, "_script", _past), patch.object(hands, "_run", _past), \
            patch.object(hands, "VERSE_SCANNER", "scan.py"), patch.object(hands, "SAY_SCANNER", "say.py"):
        hands.words_check("claude", "river shiver", word)


def _save_kind(tmp, word):
    with patch.object(hands, "_check_save_url", _past):
        asyncio.run(hands.media_save("claude", "https://cdn.discordapp.com/a.mp3", kind=word))


def _save_host(tmp, word):
    hands._check_save_url(f"https://{word}/take.mp3")


def _publish_to(tmp, word):
    dest = tmp / "pic.png"
    dest.write_bytes(b"png")
    plan = {"dest": str(dest), "copy": False, "route": "/api/images/file/pic.png", "kind": "picture",
            "made_by": "Claude", "source": str(dest)}

    async def gateway(identity, tool, arguments):
        return {"content": [{"type": "text", "text": "sent"}], "isError": False}

    async def check(url):
        return 200

    with patch.object(hands, "publish_plan", lambda *a, **k: dict(plan)), \
            patch.object(hands, "PUBLIC_BASE_URL", "https://anam.example"), \
            patch("config.ALLOWED_DISCORD_USER_IDS", [42]):
        asyncio.run(hands.studio_publish("claude", str(dest), to=word, _gateway=gateway, _check=check))


SCRIPT = "INT. KITCHEN - NIGHT\n\nAVERY\nIs the bus late again?\n\nSAGE\nTen minutes, they say.\n"


def _script_to(tmp, word):
    # The to check runs before the script is read, so stubbing the reader keeps this
    # probe free of screenplain, which is an optional install.
    with patch.object(sound, "fountain_lines", _past):
        sound.script_make("claude", text=SCRIPT, to=word)


def _mix(tmp, option, word):
    sound.mix_options({option: word}, False)


def _tidy_action(tmp, word):
    with patch.object(tidy, "tidy_list", _past), patch.object(tidy, "_file", _past), \
            patch.object(tidy, "_remove", _past), patch.object(tidy, "_restore", _past):
        tidy.studio_tidy("claude", "mine", word, ["x.mp4"], house=object())


def _tidy_to(tmp, word):
    with patch.object(tidy, "FINISHED", tmp):
        tidy._song_target(word)


def _figure_clip(tmp, option, word):
    from services import studio_figures as figs
    with patch.object(figs, "resolve_figure", _past):
        figs.figure_clip("claude", "owner-dance", **{option: word})


def _figure_word(key):
    def probe(tmp, option, word):
        from services import studio_figures as figs
        with patch.object(figs, "resolve_figure", _past):
            figs.parse_figures([{"figure": "owner-dance", key: word}])
    return probe


def _clawd_clip_acting(template):
    def probe(tmp, option, word):
        from services import studio_clawd as clawd
        clawd._clip_words(template.format(word=word))
    return probe


def _clawd_clip_shape(tmp, option, word):
    from services import studio_clawd as clawd
    with patch.object(clawd, "need_kit", lambda: None), patch.object(film_door, "_need_hyperframes", lambda: None), \
            patch.object(clawd, "_clip_words", _past):
        clawd.clawd_clip("claude", "happy", shape=word)


def _still_shot(tmp, option, word):
    from services import studio_depth as depth
    with patch.object(depth, "need_venv", _past):
        depth.plan_shot("claude", **{option: word})


def _beats_shape(tmp, option, word):
    from services import studio_depth as depth
    with patch.object(depth, "need_venv", _past):
        depth.shots_from_beats("claude", "song", shape=word)


def _beats_moves(tmp, option, word):
    from services import studio_depth as depth
    depth.parse_moves(word, [1, 2, 3])


def _alive_figure(template):
    def probe(tmp, option, word):
        from services import studio_clawd as clawd
        from services import studio_figures as figs
        with patch.object(clawd, "need_kit", lambda: None):
            figs.parse_figures([template.format(word=word)], 200.0)
    return probe


PROBES = {
    ("shot_from_still", "move"): _still_shot,
    ("shot_from_still", "shape"): _still_shot,
    ("shot_from_still", "focus"): _still_shot,
    ("shots_from_beats", "moves"): _beats_moves,
    ("shots_from_beats", "shape"): _beats_shape,
    ("clawd_clip", "acting emotion"): _clawd_clip_acting("bounce: {word}"),
    ("clawd_clip", "acting dance"): _clawd_clip_acting("{word}: happy"),
    ("clawd_clip", "shape"): _clawd_clip_shape,
    ("lyric_video_start", "alive clawd emotion"): _alive_figure("clawd alive bounce: {word}"),
    ("lyric_video_start", "alive clawd dance"): _alive_figure("clawd alive {word}"),
    ("figure_clip", "move"): _figure_clip,
    ("figure_clip", "shape"): _figure_clip,
    ("lyric_video_start", "figure move"): _figure_word("move"),
    ("lyric_video_start", "figure place"): _figure_word("place"),
    ("lyric_video_start", "figure size"): _figure_word("size"),
    ("music_video_assemble", "figure move"): _figure_word("move"),
    ("music_video_assemble", "figure place"): _figure_word("place"),
    ("music_video_assemble", "figure size"): _figure_word("size"),
    ("lyric_video_start", "look"): _lyric,
    ("lyric_video_start", "studio"): _lyric,
    ("lyric_video_start", "colors"): _lyric,
    ("lyric_video_start", "shape"): _lyric,
    ("lyric_video_start", "backdrop"): _lyric,
    ("shot_map", "shots"): _shot_map_shots,
    ("music_video_assemble", "look"): _assemble,
    ("music_video_assemble", "shape"): _assemble,
    ("music_video_assemble", "backdrop"): _assemble,
    ("film_render_start", "studio"): lambda tmp, o, w: film_door._check_studio(w),
    ("film_look", "at"): lambda tmp, o, w: hands.look_times(w, 30.0),
    ("video_cut", "verb"): lambda tmp, o, w: _video_cut(tmp, w),
    ("video_cut", "transition"): lambda tmp, o, w: hands.cut_command(
        "merge", [Path("a.mp4"), Path("b.mp4")], {"transition": w}, Path("out.mp4")),
    ("video_dress", "verb"): lambda tmp, o, w: _video_dress(tmp, w),
    ("video_dress", "position"): _dress_position,
    ("video_dress", "move"): _dress("ken_burns"),
    ("video_dress", "mode"): _dress("grain"),
    ("video_dress", "aspect"): _dress("resize"),
    ("video_dress", "quality"): _dress("resize", {"aspect": "16:9"}),
    ("video_dress", "fit"): _dress("resize", {"aspect": "9:16"}),
    ("video_dress", "format"): _dress("extract_audio"),
    ("picture_grade", "look"): lambda tmp, o, w: _grade(tmp, w),
    ("picture_finish", "do"): lambda tmp, o, w: _finish_do(tmp, w),
    ("picture_finish", "page"): lambda tmp, o, w: _finish_page(tmp, w),
    ("print_make", "kind"): lambda tmp, o, w: _print_kind(tmp, w),
    ("words_check", "kind"): lambda tmp, o, w: _words_kind(tmp, w),
    ("media_save", "kind"): lambda tmp, o, w: _save_kind(tmp, w),
    ("media_save", "url host"): lambda tmp, o, w: _save_host(tmp, w),
    ("studio_publish", "to"): lambda tmp, o, w: _publish_to(tmp, w),
    ("script_make", "to"): lambda tmp, o, w: _script_to(tmp, w),
    ("script_make", "cast voice"): lambda tmp, o, w: sound._cast({"AVERY": w}),
    ("drama_mix", "room"): _mix,
    ("drama_mix", "duck"): _mix,
    ("drama_mix", "format"): _mix,
    ("studio_tidy", "action"): lambda tmp, o, w: _tidy_action(tmp, w),
    ("studio_tidy", "to"): lambda tmp, o, w: _tidy_to(tmp, w),
}


def _rows():
    return [(r["tool"], r["option"], r) for r in vocab.known()]


def test_every_listed_option_has_a_probe():
    missing = [(t, o) for t, o, _ in _rows() if (t, o) not in PROBES]
    assert not missing, f"Give these a probe in PROBES so their words are held to the tool's check: {missing}"


@pytest.mark.parametrize("tool,option", sorted(PROBES))
def test_listed_words_pass_the_tools_own_check_and_others_are_refused(studio, tool, option):
    row = next((r for t, o, r in _rows() if (t, o) == (tool, option)), None)
    if row is None:
        pytest.skip(f"{tool}.{option} isn't in the code yet (its constant or argument is still to come)")
    probe = PROBES[(tool, option)]
    for word in row["words"]:
        try:
            probe(studio, option, word)
        except Past:
            pass
        except ValueError as exc:
            pytest.fail(f"{tool} refused its own listed {option} '{word}': {exc}")
    if row.get("checked") == "elsewhere":
        # The house lets any name of the right shape through; the ElevenLabs worker refuses the rest.
        probe(studio, option, UNLISTED)
        return
    with pytest.raises(ValueError):
        probe(studio, option, UNLISTED)


def test_every_option_names_a_real_constant_or_one_still_to_come():
    for tool, option, module, constant, *_ in vocab.OPTIONS:
        mod = vocab._module(module)
        if constant in ("SHAPES", "BACKDROPS"):
            continue
        assert hasattr(mod, constant), f"{tool}.{option} reads {module}.{constant}, which is gone"


def _own_word_lists(module_name):
    """Module-level word lists DEFINED in that module (not imported into it)."""
    import re
    mod = vocab._module(module_name)
    source = Path(mod.__file__).read_text(encoding="utf-8")
    out = {}
    for name, value in vars(mod).items():
        if not name.isupper() or name.startswith("_"):
            continue
        if not re.search(rf"^{name}\s*(:[^=\n]+)?=", source, re.MULTILINE):
            continue                                    # imported, not defined here
        items = list(value) if isinstance(value, (tuple, list, set, frozenset, dict)) else None
        if items and all(isinstance(x, str) for x in items):
            out[name] = value
    return out


def test_a_new_word_list_in_a_studio_module_must_be_known_here():
    """Catches a NEW named constant of words. It can't see a set typed inline in an if (lift it first)."""
    read = {}
    for _t, _o, module, constant, *_ in vocab.OPTIONS:
        read.setdefault(module, set()).add(constant)
    for module, skipped in vocab.NOT_WORDS.items():
        unknown = sorted(set(_own_word_lists(module)) - read.get(module, set()) - set(skipped))
        assert not unknown, (f"services/{module}.py has word list(s) {unknown} that studio_vocabulary neither "
                             f"reads (OPTIONS) nor sets aside (NOT_WORDS). If a tool checks against it, list it.")


def _studio_tools():
    menu = json.loads((ROOT / "mcp-servers.json").read_text(encoding="utf-8"))["toolMenu"]["create"]["paths"]
    return sorted({t for p in menu for t in p.get("tools", [])})


def test_a_new_studio_argument_must_be_known_here():
    """Every argument of every studio tool in the Create drawer is either an option with words here or a
    free value (FREE_ARGS). A new argument fails this until it is one or the other."""
    from fastmcp import Client
    from scripts.anam_context_mcp import mcp

    async def schemas():
        async with Client(mcp) as client:
            return {t.name: t.inputSchema for t in await client.list_tools()}

    found = asyncio.run(schemas())
    options = {(t, o) for t, o, *_ in vocab.OPTIONS}
    wanted = _studio_tools()
    assert "studio_vocabulary" in found and "studio_vocabulary" in wanted
    unknown = []
    for tool in wanted:
        assert tool in found, f"{tool} is in the Create drawer but not registered"
        for arg in (found[tool].get("properties") or {}):
            if (tool, arg) in options or arg in vocab.FREE_ARGS or f"{arg}@{tool}" in vocab.FREE_ARGS:
                continue
            unknown.append(f"{tool}.{arg}")
    assert not unknown, (f"New studio argument(s) {unknown}: add each to studio_vocabulary.OPTIONS (it takes "
                         f"fixed words) or FREE_ARGS (it takes a path, a name or a number).")


def test_the_house_grades_and_their_formulas_stay_one_list():
    assert set(pic.LOOK_NAMES) == set(pic.LOOK_FORMULAS)


def test_blank_gives_every_tool_and_about_narrows_or_refuses():
    everything = vocab.studio_vocabulary()["tools"]
    assert everything["lyric_video_start"]["look"]["words"] == list(hands.LOOKS)
    assert everything["lyric_video_start"]["look"]["default"] == "pills"
    assert everything["drama_mix"]["duck"]["default"] == "normal"
    assert everything["video_cut"]["transition"]["words"] == list(hands.CUT_TRANSITIONS)
    only = vocab.studio_vocabulary("transitions")["tools"]
    assert list(only) == ["video_cut"] and list(only["video_cut"]) == ["transition"]
    assert set(vocab.studio_vocabulary("looks")["tools"]) == {"lyric_video_start", "music_video_assemble",
                                                              "picture_grade"}
    assert list(vocab.studio_vocabulary("video_cut")["tools"]) == ["video_cut"]
    assert "lyric_video_start" in vocab.studio_vocabulary("kinetic")["tools"]
    with pytest.raises(ValueError, match="video_cut"):
        vocab.studio_vocabulary("sparkles")


def test_a_word_added_to_the_code_is_in_the_answer_without_editing_the_vocabulary():
    with patch.object(hands, "CUT_TRANSITIONS", hands.CUT_TRANSITIONS + ("iris",)):
        assert "iris" in vocab.studio_vocabulary("transition")["tools"]["video_cut"]["transition"]["words"]


def test_it_reads_and_never_writes_runs_or_reaches_out():
    with patch.object(pathlib.Path, "write_text", _past), patch.object(pathlib.Path, "write_bytes", _past), \
            patch.object(pathlib.Path, "mkdir", _past), patch.object(subprocess, "run", _past), \
            patch.object(subprocess, "Popen", _past), patch.object(socket, "create_connection", _past):
        vocab.studio_vocabulary()
        for ask in ("looks", "video_dress", "rooms"):
            vocab.studio_vocabulary(ask)
