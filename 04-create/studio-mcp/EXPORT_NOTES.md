# Export notes

This package was drawn from a private studio that runs inside one household's companion app. It was
rewritten as a standalone server rather than copied: every module, docstring, refusal, test and
example was written for a stranger, with no names, dates, paths, songs or pictures from that home.

## What was carried over

- Song finding, song folders, lyric gathering and sheet cleaning; timing known lyrics (the worker
  that runs in the media environment); the two checks after timing; numbered lines and placing a
  line by ear; the loudness envelope.
- HyperFrames lyric videos with their looks, shapes, cover colours and moving backdrops; rendering,
  snapshots and contact sheets; the music-video assembler and shot maps; palettes and LUT grades.
- The beat-map reader (line forms and the table template), the figure closet with its moves and
  layout, figure clips, video cuts (rewritten on plain FFmpeg), media info, the vocabulary tool, and
  a smaller tidy tool.
- Video dressing (`video_dress`: words, grain, vignette, speed, resize, crop, sound out, Ken Burns),
  added after the first export and rewritten on plain FFmpeg (see below).
- The optional DepthFlow camera moves and the live Clawd character, each behind its own setup.
- The job runner, rewritten generically: detached jobs, one heavy job at a time, read back by id.

## What was replaced

- The app's identity list became a free-text `identity` label.
- The app's wake timers became the optional `on_job_done` hook (nothing runs by default).
- The household's cloud-synced videos folder and its 15-minute copier became one landing rule into
  a configured output folder.
- Hard-coded tool and model paths became settings in `studio.config.json` / environment variables.
- A proprietary font became an optional `font_file` setting, with a system serif by default.
- The house's figures, songs and beat maps became one invented example song ("Paper Boats") and one
  example figure (a star drawn in code).
- Video dressing ran most of its verbs through a separate video program there. Here every verb is an
  ordinary FFmpeg filter, and nothing else is run: grain keeps the original's noise filter and its
  bitrate ceiling (with x264's grain tuning added, so the grain survives the encode); words use
  drawtext with the words in a file, a real font file always, a font per character and measured
  wrapping; the vignette is a mask multiplied over the frames, so its radius and softness mean
  what they say; speed retimes sound and picture together; resize never stretches. Ken Burns moved
  from zoompan to a sub-pixel move, because zoompan's whole-pixel steps showed in slow pans.

## What was left out

See "Not included, and why" in the [README](README.md).

## What was checked

- 206 offline tests on invented data and synthetic tones pass in a fresh virtual environment with
  only `requirements.txt` installed (4 opt-in tests need real tools and are skipped there; with
  `STUDIO_REAL_TOOLS=1` the HyperFrames ones ran and passed too). The 15 `video_dress` tests run
  FFmpeg on clips they make themselves, and skip cleanly where FFmpeg is missing.
- `video_dress`, on Windows 11 with an FFmpeg 2025 full build, on a 16-thread desktop: every verb
  run on a synthetic clip and a picture drawn in code, and frames looked at by eye (words placed,
  wrapped and fading, punctuation, an emoji, Cyrillic and Japanese intact; grain visible; the
  vignette centred; crops where asked; Ken Burns tracked frame by frame for smoothness). On a
  20-second 1080p clip: words 6 s, grain 38 to 48 s, vignette 13 s, half speed 18 s, 9:16 at 1080p
  12 s, crop 3 s, sound out 0.1 s; a 6-second 1080p Ken Burns 6 s. On a 3.5-minute 1080p clip,
  through the job path: words 45 s, half speed 78 s, grain 172 s (305 MB, at the ceiling). Anything
  estimated over about ten seconds of work runs as a job. Not tried: macOS and Linux fonts (the
  font search lists their usual folders), and colour-bitmap emoji fonts there.
- A real end-to-end run through an MCP client over stdio, on Windows 11, in an empty `STUDIO_HOME`:
  status, the vocabulary, finding and reading the example song and its beat map, timing its spoken
  lyrics, a draft lyric video with a bars backdrop and the example figure, a final vertical lyric
  video with a wash backdrop and two figures (copied into the finished folder), snapshots and
  contact sheets looked at by eye, and placing a line by ear. That run found one real bug (a tool's
  reply never came back on Windows over stdio when numpy first loaded inside a worker thread); it is
  fixed in `server.py` and described in [HELP.md](HELP.md).
- Not run for this export: the DepthFlow and Clawd add-ons end to end (their tests use stand-ins),
  macOS and Linux, GPU builds of the media environment, and very long songs.
- Privacy: the folder was scanned for names, titles, paths, accounts, tokens and long numbers, and
  every picture in it was opened and looked at. The only pictures are the three example star poses.
