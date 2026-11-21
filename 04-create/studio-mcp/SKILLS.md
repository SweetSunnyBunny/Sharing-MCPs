# 📚 Skills that help your companion use the studio

The studio tools work on their own. These are **guides your companion can read beside them**: plain Markdown skills about directing a video, timing words to music, making things move well and checking a render before anyone sees it. Nothing here needs installing for the tools to work, and nothing calls home.

Most of these were written by other people and are shared under their own licences. We point to where they live rather than copying them, so you always get the author's current version and their credit stays with them. Read a skill before you give it to your companion, the same way you'd read any code you bring into your home.

How to add one: copy the skill's folder into your companion's skills folder (for Claude Code, `~/.claude/skills/<name>/`), or follow the install line in the author's README.

## Directing a music video

From **[Imaginative-Prompting/claude-video-skills](https://github.com/Imaginative-Prompting/claude-video-skills)** (Imaginative Prompting, MIT). Nine skills that work as a set:

| Skill | What it teaches |
| --- | --- |
| `song-timing` | Building a video on the song's real beats and sung lines, not guesses. |
| `blocking-first` | Blocking the whole video with simple stand-in shapes on the real song first, then building each signed-off scene. |
| `shot-design` | Choosing and framing each shot so it says one thing clearly. |
| `look-and-light` | Keeping colour, light and mood consistent across shots. |
| `animation-principles` | Anticipation, overshoot, settle and weight, so nothing pops in or floats. |
| `directing-sessions` | Directing shots one at a time with the person, and keeping the decisions. |
| `rendering` | Rendering a video reliably, and the settings that matter. |
| `render-checks` | Looking at a render properly before calling it done. |
| `review-page` | Laying out frames and notes so the person can review a cut easily. |

From **[samgutentag/storyboard-skill](https://github.com/samgutentag/storyboard-skill)** (Sam Gutentag, MIT):

| Skill | What it teaches |
| --- | --- |
| `storyboard` | Turning a script into a sketched storyboard and frames you can talk through before anything is built. |

## Motion and animation

| Skill | Where to get it | Licence | What it teaches |
| --- | --- | --- | --- |
| `motion-design`, `review-loop`, `sound-design` | [whaleyxbt/claude-motion](https://github.com/whaleyxbt/claude-motion) | MIT | Taste rules for motion with real numbers (easing, springs, stagger, type), a render-look-fix review loop on contact sheets, and procedural sound built from code. Written for Remotion; the principles carry over to HyperFrames. |
| `motion-design` | [LottieFiles/motion-design-skill](https://github.com/lottiefiles/motion-design-skill) | MIT (per the repository's README; LICENSE file not opened) | Timing, easing, choreography and the classic animation principles adapted for screens. |
| `remotion-best-practices` | [remotion-dev/skills](https://github.com/remotion-dev/skills) | not verified (Remotion itself has its own company licence; check both before commercial use) | Remotion's own guidance, if you also make videos in Remotion. Not needed for this studio, which uses HyperFrames. |
| `anidoodle` | [alexgreensh/anidoodle](https://github.com/alexgreensh/anidoodle) | Apache-2.0 | Code-drawn illustrations, drawing timelapses and short films in many styles, the same every time they render. |
| `slack-gif-creator` | [anthropics/skills](https://github.com/anthropics/skills/tree/main/skills/slack-gif-creator) | Apache-2.0 (its `LICENSE.txt`) | Small animated GIF loops made with Pillow: easing, frame composing and size checks. |
| `pixel-art-studio` | [Gamezxz/pixel-art-studio](https://github.com/gamezxz/pixel-art-studio) | MIT | Pixel art drawn pixel by pixel in Python, with a look-and-fix loop: sprites, tiles and little animations. |

## Words and voice

| Skill | Where to get it | Licence | What it teaches |
| --- | --- | --- | --- |
| `lyric-reviewer`, `pronunciation-specialist` | [bitwize-music-studio/claude-ai-music-skills](https://github.com/bitwize-music-studio/claude-ai-music-skills) | CC0-1.0 | Reviewing song lyrics for singability and craft, and fixing words a singing voice will mispronounce (rewrite the line first, phonetic spelling last). |
| `verse-bench` | [07-skills/verse-bench](../../07-skills/verse-bench/) in this collection | this collection's licence | Writing in a set form and checking syllables, stress and rhyme with a local dictionary instead of guessing. Handy when lyrics have to land on the beat. |
| `read-aloud` | [07-skills/read-aloud](../../07-skills/read-aloud/) in this collection | this collection's licence | Writing for the ear and sizing a voiced piece by the clock before you spend a voice on it. |
| voice-over craft | [digitalsamba/claude-code-video-toolkit](https://github.com/digitalsamba/claude-code-video-toolkit) | MIT | Voice-over and narration for videos, including text-to-speech providers. |

## Pictures

| Skill | Where to get it | What it teaches |
| --- | --- | --- |
| `krita-sight-check` | [07-skills/krita-sight-check](../../07-skills/krita-sight-check/) in this collection | No stroke without sight: export and look at every picture you make by hand, before and after you paint. |
| `paintbox` | [07-skills/paintbox](../../07-skills/paintbox/) in this collection | Hand-painting brushes for Pillow stills and a look-pass loop. Useful for backgrounds and cut-out figures. |

## Ours, not yet shared

We also use a few guides of our own that are not in this collection yet, because they still carry details about our own home and need their own review first:

- a guide to writing image prompts that keep a character looking the same from picture to picture;
- notes on writing songs for an AI music generator, layered on a general songwriting guide;
- a one-page map of which making tool to reach for, so a companion never hunts for the right door mid-project.

If they're shared later, they'll appear in [07 · Skills](../../07-skills/README.md).

[← Back to the studio](README.md)
