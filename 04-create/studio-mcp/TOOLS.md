# Every studio tool

Every tool takes `identity`: a free-text "who is making this" label (any name; blank means
`companion`). It names the maker's work folder and is written on job records; it grants nothing.
Option words forgive case and stray spaces; `studio_vocabulary()` lists them all. A refusal is one
plain sentence and means nothing was started or written.

Tools that start a **job** answer at once with a `job_id`; read it with
`film_render_status(job_id, wait_s=40)`.

## Setup and jobs

### `studio_status()`
Every setting and which parts are installed. Reads only.
Returns `settings`, `pieces` (each with `ready` and `needed_for`), `ready_for_lyric_videos`.

### `film_render_status(job_id="", wait_s=0, limit=5)`
One job (waits up to 40 s for it to end), or your latest few when `job_id` is blank.
`film_render_status(job_id="companion-20260101120000-ab12", wait_s=40)`
Returns the job record: `status` (queued, running, done, failed), `stage`, and on the end `out`,
`landed`, `next_step`, or `error` with `log_tail`.

### `studio_vocabulary(about="")`
The words every option takes, read from the code each time. `about` narrows it to a tool, an option,
a word or a topic (looks, transitions, moves, shapes, backdrops, figures, camera, clawd, dressing).
`studio_vocabulary(about="backdrop")` → `{tools: {lyric_video_start: {backdrop: {words: ["", "bars", "wash", "pulse"], ...}}}}`

### `studio_tidy(action="list", items=[], older_than_days=0, to="finished")`
`list` (changes nothing), `remove` (into `STUDIO_HOME/holding` for 30 days, then gone by
themselves), `restore`, `file` (copy a finished video of yours into the finished folder). Only
things provably yours; never song folders, timing, the closet or the output folder's files.
`studio_tidy(action="remove", items=["<an exact path the list gave>"])`

## Songs

### `song_find(query="", limit=10)`
Every song in your music folders and song folders, one row per song.
`song_find(query="paper boats")` → `songs: [{title, audio, folder, lyrics_in_folder, lyrics_beside,
references, key_frames, clips, vocal_stem, prepared}]`, `folders_waiting`.

### `song_folder(song, make=false, shots=false)`
What one song's folder holds and is missing, in plain words. `make=true` starts a new, empty song
folder (only inside `STUDIO_HOME`). `shots=true` lists every timed key frame as a shot.
`song_folder(song="Paper Boats")` → `says: "has: the song, lyrics, a beat map; missing: references, the timing"`
- references: pictures in `references/` and pictures straight in the folder itself (`in_folder_itself`;
  says "1 reference (in the folder itself)"). Never a key frame by name, a picture the studio made,
  or a shot still beside its clip (`shot2.png` by `shot1.mp4`: counted in `shot_pictures`).
  `cover.png` or `<song>.png` is a reference and the palette's cover too (`may_be_cover`).

### `song_prepare(song, lyrics="", lyrics_path="", redo=false)` (job)
Beats, downbeats and a time for every lyric line. Lyrics: passed in, else the song's folder, else
beside the song, else the words it was last timed with. Never transcribed.
`song_prepare(song="Paper Boats")` → job; when done: `lines`, `timed`, `weak_lines`, `unsheeted`, `ask`.

### `song_lines(song, around="")`
The timed lines, numbered. `around="1:20"` or a few words narrows it. Reads only.
→ `lines: [{line, text, section, start: "0:01.4", end, seconds, placed_by?, flag?}]`, `unsheeted`, `says`.

### `song_line_set(song, line, start="", end="", note="")`
Give one line the times a person hears. Only times change; the line is then trusted by the checks.
`song_line_set(song="Paper Boats", line=4, end="0:18")` → `before`, `after`, `backup`, `check`, `says`.

## Lyric videos and music videos

### `lyric_video_start(song, title, look="pills", background="", made_for="", version="", lyrics="", lyrics_path="", credit="", colors="", draft=false, shape="landscape", backdrop="", figures=None)` (job)
Times the song if needed, builds `projects/hf-lyric-<title>[-shape]`, checks it, renders it and
copies a final into the output folder.
`lyric_video_start(song="Paper Boats", title="Paper Boats", backdrop="bars", draft=true, figures=["star-happy bounce left"])`
- look: `pills` | `kinetic`. colors: `""` | `cover`. shape: `landscape` | `square` | `vertical`.
  backdrop: `""` | `bars` | `wash` | `pulse`.
- figures: up to 4, each a few words: `"<figure> [move] [place] [size] [from m:ss] [to m:ss] [until m:ss then <pose or move>]"`.
→ job; when done: `out`, `landed` (empty for a draft), `check`, `weak_lines`, `unsheeted`, `next_step`.

### `film_look(what, at="beats")`
A numbered contact sheet, returned as a picture. `what`: a video path, a job id, or a project
folder name (snapshotted without rendering). `at`: `beats`, `every 5`, or `"3, 6.5, 80"`; at most 16
frames. Frames never leave your computer.
`film_look(what="hf-lyric-paper-boats", at="3, 11")`

### `film_render_start(project, title="", version="", draft=false, crf=None, workers=None)` (job)
Render any project in `STUDIO_HOME/projects` (an assembled music video, a figure clip).
`film_render_start(project="hf-mv-paper-boats", title="Paper Boats")`

### `beat_map_read(song)`
The beat map in the song's folder, beat by beat, words exactly as written, with key frames, gaps,
overlaps and every line it couldn't read. Never writes. Template: [BEAT_MAP_TEMPLATE.md](BEAT_MAP_TEMPLATE.md).
→ `beats: [{n, start, end, seconds, words, heading?, key_frames, in_song?, end_assumed?, read_as?, notes?, joined_lines?}]`,
`gaps`, `overlaps`, `without_key_frame`, `unread`, `joined` (lines an Enter broke off a beat, joined
back onto it with one space: `{line_no, text, onto_beat, onto_line, why}`).

### `shot_map(song, title="", shots=None)`
A timed song as a markdown shot map (one block per section, or `shots="beat_map"` for one per beat)
plus `shots.json` for the assembler, in your work folder.
→ `shot_map`, `shots_json`, `outline`, `flagged`, `unsheeted`.

### `music_video_assemble(song, title, shots, lyrics=true, look="pills", made_for="", version="", colors="", credit="", shape="landscape", backdrop="", figures=None)`
Your clips and stills on the song, as one checked project (not rendered).
`music_video_assemble(song="Paper Boats", title="Paper Boats", shots=[{"start": 0, "clip": "D:/clips/kitchen.mp4"}, {"start": 9, "end": 14, "clip": "D:/stills/stream.png"}])`
→ `project`, `gaps`, `check`, `next_step` (snapshot with `film_look`, then `film_render_start`).

## Figures

### `figure_closet(who="")`
What is in the closet (and the example star), with names, moves, places and sizes. Reads only.

### `figure_add(picture, who, pose)`
Put a cut-out PNG (see-through background) into the closet as `<who>-<pose>`. Refuses a picture
that isn't cut out; never removes a background; never overwrites.
`figure_add(picture="D:/art/fox_wave.png", who="fox", pose="wave")`

### `figure_clip(figure, move="bounce", song="", seconds=8, shape="square", background="", draft=true)` (job)
A short clip of one figure doing one move, on a timed song's beats or at 100 BPM.
`figure_clip(figure="star-happy", move="spin")`

## Cutting, colour and files

### `video_cut(verb, inputs, options={}, out_name="")`
`trim` [video] (start, end or duration), `merge` [videos...] (transition, transition_duration),
`swap_audio` [video, audio] (volume, fade_in, fade_out, start_time, mix), `fade` [video] (fade_in,
fade_out), `from_frames` [folder] (fps, crf, pattern, start, audio). A new file in your work folder.
`video_cut(verb="merge", inputs=["a.mp4", "b.mp4"], options={"transition": "dissolve"})`
→ media info of the new file, `megabytes`, `took_seconds`.

### `video_dress(verb, input, options={}, out_name="")` (a job when long)
Words on a video, film grain, a vignette, speed, a new size or shape, a crop, its sound on its own,
or a still picture made to drift. Plain FFmpeg, one verb and one input at a time; a new file in your
work folder, never over an existing one. Times are seconds or `m:ss`. `kenburns`, `noise` and
`audio` are taken as `ken_burns`, `grain` and `extract_audio`; an option a verb doesn't take is
refused with the ones it does.
- `text` [video]: `text` (the words; a line break in them starts a new line), `position` (`bottom`,
  `top`, `center`, `top-left`, `top-right`, `bottom-left`, `bottom-right`), `start`, `end` or
  `duration`, `size` (pixels; about an eighteenth of the frame's height by default), `color` (`white`
  or `#RRGGBB`), `font` (a `.ttf`/`.otf`/`.ttc` you have), `shadow` (`true`).
  Lines that would run off the frame wrap; the words fade in and out over a quarter of a second.
  Every character is drawn in the first font that has it (an emoji or a word in another script
  finds a system font that can draw it, in one colour); one no font has is left out and named in
  `left_out`. Needs FFmpeg's drawtext filter and a font file (a system one is found by itself).
  `video_dress(verb="text", input="D:/clips/walk.mp4", options={"text": "Chapter one: the road", "position": "top", "start": 1, "duration": 4})`
- `grain` [video]: `intensity` 0-1 (`0.1`), `mode` (`film`: brightness specks; `digital`: with a
  little colour speckle; `color`: strongly coloured specks), `static` (`false`: the grain moves).
  `video_dress(verb="grain", input="D:/clips/walk.mp4", options={"intensity": 0.15, "mode": "film"})`
- `vignette` [video]: `intensity` 0-1 (`0.5`, how dark the corners get), `radius` 0-1 (`0.45`, where
  the darkening starts), `smoothness` 0-1 (`0.5`, how gently it falls off). Always centred.
  `video_dress(verb="vignette", input="D:/clips/walk.mp4", options={"intensity": 0.6})`
- `speed` [video]: `factor` 0.25-4 (`0.5` is half speed). The sound is retimed with the picture at
  the same pitch; a silent video stays silent. Slow motion repeats frames, it doesn't invent new ones.
  `video_dress(verb="speed", input="D:/clips/walk.mp4", options={"factor": 0.5})`
- `resize` [video]: `aspect` (`16:9`, `9:16`, `1:1`, `4:3`, `4:5`, `21:9`), `quality` (the short
  side: `low` 480, `medium` 720, `high` 1080, `ultra` 2160; blank = as big as the video allows),
  `fit` (`cover`, the default: the frame is filled and the middle kept, nothing stretched, no bars;
  `contain`: the whole picture with black bars), or `width`/`height` in pixels instead of an aspect.
  `video_dress(verb="resize", input="D:/clips/walk.mp4", options={"aspect": "9:16", "quality": "high"})`
- `crop` [video]: `width`, `height`, `x`, `y` in pixels (blank `x`/`y` = centred).
  `video_dress(verb="crop", input="D:/clips/walk.mp4", options={"width": 1080, "height": 1080})`
- `extract_audio` [video]: `format` (`mp3`, `aac` (saved as `.m4a`), `wav`, `ogg`, `flac`).
  `video_dress(verb="extract_audio", input="D:/clips/walk.mp4", options={"format": "wav"})`
- `ken_burns` [png/jpg/webp still]: `seconds` (`6`), `move` (`in`, `out`, `left`, `right`, `up`,
  `down`), `zoom` 1-2 (`1.15`), `size` (`1920x1080`), `fps` (`30`). An eased, sub-pixel move, so a
  slow drift doesn't shimmer or step.
  `video_dress(verb="ken_burns", input="D:/stills/harbour.png", options={"move": "right", "seconds": 8})`

→ media info of the new file, `megabytes`, `took_seconds`, `next_step` (`film_look` to see it), and
what was done (`lines`, `font`, `fitted`, `left_out`...). A long dressing (estimated at more than
about ten seconds of work, such as grain on a whole song at 1080p) answers at once with a `job_id`,
`estimated_seconds` and `why_a_job`: read it with `film_render_status(job_id, wait_s=40)`.

### `media_info(path, loudness=false)`
Length, size, frame rate and sound of a video; length and sound of a song (cover art is reported as
`cover_art`, not video); size of a picture. `loudness=true` adds LUFS and true peak.

### `picture_palette(image, colors=6)`
Main colours of a picture, a song's cover art or a video's middle frame, a swatch strip, and lyric
colours checked for readable contrast.

### `picture_grade(source, lut="", look="", strength=1.0, name="")`
One `.cube` LUT (yours, or `warm`, `cool`, `dusk`, `faded`) on a still or a video, the same colour on both.

## Optional add-ons

### `shot_from_still(picture="", move="push_in", seconds=0, shape="landscape", strength=1, song="", beat=0, focus="")` (job)
A still becomes a camera shot with parallax. Needs [the DepthFlow add-on](addons/depthflow/README.md).
moves: `push_in`, `pull_back`, `slide_left`, `slide_right`, `rise`, `sink`, `orbit`, `breathe`, `travel`.
`shot_from_still(song="Paper Boats", beat=3, move="push_in")` → `clip`, `depth_map`, `shot` (for the assembler).

### `shots_from_beats(song, moves="", strength=1, shape="landscape")` (job)
The same for every beat of the beat map with exactly one key frame.

### `clawd_clip(acting, song="", seconds=8, shape="square", background="", draft=true)` (job)
The live character acting. Needs [the Clawd add-on](addons/clawd/README.md).
`clawd_clip(acting="bounce: happy, 0:03 surprised, 0:05 love")`
