# When something goes wrong

Every problem here is one we actually ran into. Each says what you see, why it happens, and what
to do. If yours isn't here, `studio_status()` shows every setting and which pieces are missing,
and a failed job carries the last lines of its log (`film_render_status(job_id)`).

## Lyrics and timing

**A lyric line stays on screen for twenty seconds, or the words arrive late.**
*Why:* the take sings more than the sheet: an extra chorus, a hook three times, a held note. The
aligner can only place the words it is given, so it stretches a sheet line over singing it has no
words for. *What to do:* look at `weak_lines` on the job (or the `flag` on each line in
`song_lines(song)`). Either add the sung repeats to the lyrics file (the words **as sung**) and run
`song_prepare` again, or place that one line by ear with `song_line_set(song, line, start, end)`.

**"There is singing from 3:40 to 3:58 that has no words on the sheet", but the end of the song is only humming.**
*Why:* the check is right: there is voice there and no words. Humming, an "ooh" or a breath can
trigger it. *What to do:* nothing needs fixing. Write a short note in `song.tuned.md` in the song's
timing folder (for example "3:40 to the end is soft humming, no words, that is correct"). The
report then quotes your note, so nobody chases it again.

**"I need the lyrics for this one", but the lyrics are right there beside the song.**
*Why:* the file isn't named one of the ways the studio looks for. *What to do:* name it like the
song: `Paper Boats.md` or `Paper Boats.txt` beside `Paper Boats.mp3`, or `Paper Boats lyrics.md`,
`Paper Boats_lyrics.md`, `Paper Boats-lyrics.md`. Inside the song's own folder, `lyrics.md` or any
file with "lyrics" in its name works too. An empty file doesn't count, and a beat map or story
notes file is never taken as lyrics. Or pass `lyrics=` or `lyrics_path=` yourself.

**`song_folder` says "missing: references", but there is a picture right there in the song's folder.**
*Why:* older versions only looked inside `references/`. Now a picture straight in the folder
counts too, so this means the picture is left out on purpose: it is named like a key frame
(`03_0-09_boat.png`, which belongs in `key_frames/`), it carries a name the studio gives its own
output (`..._cover_1a2b3c4d.png`, `..._depth.png`, `..._palette.png`), or it is a shot still
(`shot2.png` or `chorus1.png` beside `shot1.mp4`; counted in `references.shot_pictures`).
*What to do:* nothing, if it is a shot or a key frame. If it really is a picture to draw from,
give it a describing name (`keeper_character_sheet.png`) or move it into `references/`.

**A beat in the beat map stops halfway through its sentence, and the rest is in `unread`.**
*Why:* Enter was pressed in the middle of a long Scene (easy on a phone), so the rest landed on
the next line with no time in front. The reader joins such a line back onto its beat by itself
(listed in `joined`, and `says` reads "1 broken line joined onto beat 4") when it is sure: the
line closes a quotation left open above, or the row above has no closing `|` and this line
carries the rest of the bars, or it starts in lower case under a beat that stops on "and", "the",
a comma. Anything less sure (a short line that could be a heading like `CHORUS`, a capitalised
line under a beat that could have ended) is left in `unread` rather than guessed. *What to do:*
nothing, if it is in `joined`. If it is still in `unread`, delete the line break in the file so
the row is one line again; nothing in the studio ever edits the file for you.

**"'paper boats' matches 2 songs. Pass the path of the one you mean".**
*Why:* two files have a title with those words (a song and its remix, say). *What to do:* pass
the path from `song_find` as `song=`.

**The title, the style notes, or a sound cue like `(thunder)` gets timed as if it were sung.**
*Why:* a lyric sheet copied from a music generator often carries a Title / Style block, and a line
in parentheses is treated as sung (backing vocals usually are). *What to do:* the studio drops
`Title:`/`Style:` blocks and headings by itself; check `lyrics.txt` in the timing folder to see
exactly what it kept. Delete sound cues from the sheet if they shouldn't be on screen, then time again.

**The song changed, or the words changed, and the old timing is still used.**
*Why:* the studio reuses a timing made with the same words. *What to do:* new words time it again
by themselves. If you placed lines by hand, it refuses to throw them away: pass `redo=true`.

**The first timing of the day is slow.**
*Why:* the models load from a cold disk the first time (the separation model, the beat model,
the aligner). The very first run also downloads the separation model (about 65 MB) and the beat
model. *What to do:* wait; later runs are much quicker. A vocal stem beside the song (a file named
like `Paper Boats (Vocals).wav`) skips the slowest step.

## Media files

**An mp3 is described as a video.**
*Why:* many mp3s carry their cover art as a picture "stream", and a naive reader calls that video.
*What to do:* `media_info` reports cover art as `cover_art`, not video. If another tool you use
says "video", it is probably the cover.

**Text files read with odd characters (curly quotes turn into `â€™`).**
*Why:* on Windows, Python may read text in the old local encoding instead of UTF-8. *What to do:*
the studio reads and writes UTF-8 everywhere. If you run its scripts yourself, use
`python -X utf8 ...`, as the examples here do.

**Shell commands mangle quotes and backslashes when your companion writes files.**
*Why:* "heredoc" tricks in a shell treat backslashes and quotes specially, and on Windows the
result is often a broken path or a broken script. *What to do:* have your companion write files
with its file-writing tool, not through a shell, and run scripts as files. The studio's tools mean
you rarely need a shell at all.

## Dressing a video (`video_dress`)

**Words with an apostrophe, a colon, a comma or a % break the command, or come out changed.**
*Why:* FFmpeg reads a filter's settings through two layers of quoting, and a `:` or `'` inside the
words (or a Windows path's `C:\`) ends a setting early. A `%` starts one of drawtext's own
placeholders, so `100%{...}` can turn into a number. *What to do:* nothing, with `video_dress`: the
words go to FFmpeg in a text file, never inside the command, with placeholders switched off, and
every path in the filter is escaped. If you build your own drawtext commands, do the same.

**FFmpeg stops with no message at all (on Windows, exit code 3221225477) when putting words on a video.**
*Why:* given no font file, drawtext asks fontconfig to find one, and a Windows build with no
fontconfig setup crashed instead of saying so. *What to do:* the studio always hands FFmpeg a real
font file: yours (`font=`), the `font_file` setting, or one it finds in the usual system font
folders. If it says it couldn't find a font file, pass `font=` or set `font_file`.

**An emoji or a word in another script turns into an empty box, or is missing.**
*Why:* one font rarely has every character, and drawtext draws only what its font has. *What to do:*
`video_dress` draws each character in the first font that has it (on Windows the emoji come from
the system emoji font, in one colour, the text's own). A character no font on the computer has is
left out, and the reply names it in `left_out`; give a font that has it with `font=`.

**Latin or Cyrillic letters look oddly wide or spaced out next to Japanese or Chinese words.**
*Why:* a font made for Japanese or Chinese often draws other alphabets with wide, spaced letters, and
we first picked one font for the whole line because it was the only one with every character.
*What to do:* nothing now: a plain sans leads and the other fonts only fill in what it can't draw.
If you want one look for the whole line, give a font with `font=`.

**Film grain disappears after encoding, or a grainy clip comes out huge.**
*Why:* grain is noise, and noise doesn't compress. Left alone, the encoder either smooths most of it
away (at the usual quality setting a flat grey patch kept only about 40% of its grain) or, told to
keep it, spends many times the usual size on it. *What to do:* `video_dress` encodes grain with
x264's grain tuning (about 75% kept) under a bitrate ceiling of 12 Mbit/s, so a 1080p minute stays
under about 90 MB. Start around `intensity` 0.1 to 0.2; above about 0.3 it reads as heavy noise.

**A slow Ken Burns pan steps or shimmers instead of gliding.**
*Why:* FFmpeg's zoompan moves its window by whole pixels, so a slow pan moves 1.5 pixels, then 2.5,
then 1.5, and a zoom breathes in and out; even working three times larger didn't smooth it.
*What to do:* nothing, with `video_dress`: it moves a sub-pixel window (the perspective filter,
bicubic) along an eased path. Measured frame to frame, the motion follows the ease without steps.

**`video_dress` answered with a `job_id` instead of a file.**
*Why:* that dressing would take longer than a tool call should wait (grain on a whole song at
1080p is several minutes of work). *What to do:* `film_render_status(job_id, wait_s=40)` until it says
done; `estimated_seconds` gives an idea of how long.

## Rendering

**A render or a check reports "failed" though it found nothing wrong.**
*Why:* a check that finds nothing prints "0 errors, 0 warnings" (not "0 error(s)"), and a reader
that only knows one of those forms, or that just looks for the word "error", calls a clean project
failed. *What to do:* the studio asks HyperFrames for its JSON report and reads its counts, and its
plain-text fallback reads both forms. If you build your own checks on top, do the same. The job's
`log_tail` always shows what HyperFrames really said.

**A tool's reply never comes back (Windows, the server started by an app over stdio).**
*Why:* when numpy loaded for the very first time inside a tool's worker thread while the stdio
transport was reading its input, the load hung forever. Found while testing this package. *What to
do:* nothing, in this version: `server.py` loads numpy and Pillow on the main thread before the
server starts. If you add a tool that needs another compiled library, import it there too.

**A white or grey flash during a colour change.**
*Why:* a CSS filter string (`"blur(4px) brightness(1.2)"`) was tweened as text, and some frames
interpolate badly. *What to do:* animate a number in a CSS variable instead. The studio's own pages
never tween a filter string; this matters when you build your own on top of them.

**A page takes minutes to load, or the check times out.**
*Why:* thousands of tweens: one per beat, or one per loudness value. *What to do:* use ONE tween
per moving property over the whole film, with an easing function that reads the data. The
studio's backdrops and figures work this way. See [LESSONS.md](LESSONS.md).

**A test video or a draft turned up in the finished folder.**
*Why:* it was rendered as a final. *What to do:* use `draft=true` for anything you only want to look
at. Drafts stay in the project's `out/drafts/` and never land in the output folder. Finals of whole
songs land in the finished folder; other clips land in `clips/`. `studio_tidy` takes leftovers away.

**A job says "done" but there is no video yet.**
*Why:* in some setups a job only hands the work on to another job. *What to do:* in this studio a
lyric video job is done only when the video exists: its `out` names the file and `landed` names the
copy. If a job is still running, `film_render_status(job_id, wait_s=40)` waits for it.

**"The tool refused my option word."**
*Why:* options take a fixed set of words (looks, shapes, backdrops, moves, transitions...). Case and
stray spaces don't matter, but spelling does. *What to do:* `studio_vocabulary()` lists every word
every option takes, with its default; `studio_vocabulary(about="backdrop")` narrows it.

## Figures

**Two figures are drawn on top of each other in a narrow (vertical) frame.**
*Why:* each figure was placed on its own. *What to do:* the studio lays all figures out together
in equal slots, each shrinking to fit; if you still see an overlap, use `small` or fewer figures.

**White specks left inside the hair (or between fingers) of a cut-out.**
*Why:* the cut-out still has a little of its old background where the outline is complicated.
*What to do:* the studio never removes backgrounds or "fixes" pictures. Clean the cut-out in your
image editor and add it again under a new pose name.

**White speckles or a pale ghost around a painted character on a dark background.**
*Why:* the painting brush can't paint on transparency, so it was painted on white and black and its
transparency recovered; the faintest washes survive as speckle or a pale halo. *What to do:* the
live character add-on drops the faintest and the pale see-through washes; see `addons/clawd/README.md`.

**The painter for the live character is very slow.**
*Why:* the browser picked the integrated graphics chip instead of the faster one. *What to do:* the
add-on asks for the high-performance GPU; on a laptop you may also need to set the browser to the
high-performance GPU in your operating system's graphics settings.

## Camera moves from a still (optional DepthFlow add-on)

**A near object smears against the background at the edge of the frame.**
*Why:* parallax breaks where something near meets something far (leaves against the sky, a window
frame). Many thin edges smear more than one big one. *What to do:* lower `strength`, choose a move
that travels less (`breathe`, `orbit`), or crop so the near object is out of frame.

**A travel shot looks soft.**
*Why:* travelling crops in, so the frame is upscaled (the reply says by how much). *What to do:*
start from a bigger picture, or travel less. Past about 2.1 times it is refused.

**A vertical travel shows mirrored copies of the picture.**
*Why:* a vertical frame from a landscape picture can only see its middle; the renderer mirrors past
the edge. *What to do:* that is why travel is refused in vertical. Use a still move, or a square frame.

**DepthFlow never exits after a render, or fetches a sample picture from the internet.**
*Why:* its file-watcher thread keeps Python alive after a render, and given no picture it downloads
a sample wallpaper. *What to do:* nothing: the add-on renders one clip per process and exits hard,
always passes a local picture, and runs fully offline (each clip's record counts network attempts;
it should say 0). See `addons/depthflow/README.md`.

**DepthFlow's first shot of the day takes over a minute.**
*Why:* PyTorch and the depth model load from a cold disk. *What to do:* wait; the next shots take
about one to one and a half seconds of work per second of shot. (The depth model uses an NVIDIA GPU
through PyTorch when there is one; the renderer itself may use the integrated graphics, and is quick
either way.)
