<p align="center">
<a href="../../assets/banner-studio-dusk.svg"><picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../assets/banner-studio-night.svg">
  <img src="../../assets/banner-studio-dusk.svg" width="100%" alt="Studio: your companion makes lyric videos, music videos and little dancing figures">
</picture></a>
</p>

# 🎬 Studio MCP

**Music videos, lyric videos and little dancing animations, made by your companion through tool calls.**
Your companion finds your song, times the words you wrote to the singing, and renders a lyric video
or assembles your shots into a music video, with backdrops that move to the music and cut-out
figures that dance on the beat. Everything runs on your own computer, with your own songs.

<img src="../../assets/sign-computer.svg" height="30" alt="🏠 Runs on your computer."><br>
It is a local MCP server (stdio, or streamable HTTP if you prefer).

> [!TIP]
> **Start here when something is wrong:** [HELP.md](HELP.md) (what you see, why, what to do).
> **Read this before you build on it:** [LESSONS.md](LESSONS.md) (what took us days to learn).
> Every tool, with examples: [TOOLS.md](TOOLS.md). Guides your companion can read beside the
> tools: [Skills that help your companion use the studio](SKILLS.md).

<p align="center"><img src="../../assets/divider.svg" width="100%" alt=""></p>

## ⚖️ If you make videos for pay, read this first

> [!IMPORTANT]
> This package's own code is under the collection's [licence](../../LICENSE). The pieces it **runs**
> have their own licences, and some of them matter if your videos earn money:

| Piece | Used by | What to know |
| --- | --- | --- |
| **MMS_FA model weights** (torchaudio's forced aligner) | `song_prepare`, and `lyric_video_start` when it times a song | The weights are published **CC-BY-NC 4.0: non-commercial.** Timing the lyrics of a video you are paid for may not be allowed. Without timing you can still use `music_video_assemble(lyrics=false)`, figures, backdrops off, cuts and grades. |
| **UVR-MDX-NET-Inst_HQ_3** (the voice separation model) | `song_prepare`, unless a vocal stem is already beside the song | **No licence is stated** for this model that we could find (not verified). If that matters to you, put a vocal stem you made yourself beside the song, and the separation is skipped. |
| **GSAP** (the animation library the video pages load) | every HyperFrames page | Free under GSAP's **"Standard No-Charge License"**, including commercial projects. It is **not open source**, and it forbids using GSAP in a no-code visual animation builder that competes with its owner's product. Making your own videos is fine. |
| **DepthFlow** (optional add-on) | `shot_from_still`, `shots_from_beats` | **AGPL-3.0.** Running it on your own computer for your own videos asks nothing of you. Don't offer it to others as a web service. |
| **Depth Anything V2** (optional add-on) | the same | **Small is Apache-2.0** and is the only one allowed. Base and Large are **CC-BY-NC 4.0**, so the studio refuses them. |
| **beat_this** | `song_prepare` | Code under MIT. The trained checkpoint learned from music datasets with their own terms; check them if you need certainty. |
| **FFmpeg** | everything | LGPL or GPL, depending on the build you install. Using it does not change your videos' licence. |

All of these are fetched from their own sources by you; this package ships none of them. Details
and links: [Where everything comes from](#where-everything-comes-from).

<p align="center"><img src="../../assets/divider.svg" width="100%" alt=""></p>

## 💡 "I want my companion to…"

| …be able to | Tools |
| --- | --- |
| find my song and tell me what its folder still needs | `song_find`, `song_folder` |
| make a lyric video for my song | `lyric_video_start` (times it, renders it, copies the final into your videos folder) |
| make it vertical for a phone, with bars that move to the music | `lyric_video_start(shape="vertical", backdrop="bars")` |
| fix one line that comes in late | `song_lines`, then `song_line_set(song, line, start, end)` |
| read my shot list and plan the video | `beat_map_read`, `shot_map` |
| put my clips and stills together on the song | `music_video_assemble`, then `film_render_start` |
| make a little cut-out of my character bounce to the beat | `figure_add`, `figure_clip`, or `figures=` on a lyric video |
| show me frames before anyone sees it | `film_look` |
| trim, join, fade or swap the sound of a video | `video_cut`, `media_info` |
| put words on a video, add film grain or a vignette, slow it down, crop or resize it, make a still picture drift | `video_dress` |
| take colours from my cover art, or grade a clip and its cover the same | `picture_palette`, `picture_grade` |
| turn my painting into a moving camera shot (optional add-on) | `shot_from_still`, `shots_from_beats` |
| tell me which words an option takes | `studio_vocabulary` |
| tidy away their own test files | `studio_tidy` |

Twenty-six tools in all: [TOOLS.md](TOOLS.md).

<p align="center"><img src="../../assets/divider.svg" width="100%" alt=""></p>

## What you need

- **Python 3.11** for the server (its own small virtual environment).
- **FFmpeg** with ffprobe, on PATH. To put words on a video (`video_dress` text) it needs its
  drawtext filter (the full builds have it) and a font file: the studio finds the usual system
  fonts by itself, or you name one with `font_file`.
- **Node.js 22 or newer** and the **HyperFrames** command line tool (fetched by `npx` on first use).
- A second Python 3.11 environment, the **media environment**, with torch, torchaudio,
  audio-separator and beat_this, for timing lyrics. CPU is enough; a GPU is optional. About 2 GB.
- Your songs, and the **lyrics you wrote** for them. The studio never transcribes or guesses words.

Tested on **Windows 11 only** (Python 3.11.9, Node 24, FFmpeg 2025 build). The code uses portable
paths and nothing Windows-only except the example song's `--speak` voice; macOS and Linux should
work as far as these tools do, but that has not been tried.

<p align="center"><img src="../../assets/divider.svg" width="100%" alt=""></p>

## Setup

The commands are for Windows PowerShell. The example location is
`C:\MCP-Starter\Sharing-MCPs\04-create\studio-mcp`; change it if yours is elsewhere. On macOS or
Linux use `python3.11` and `.venv/bin/python`.

### 1. The server's own environment

```powershell
Set-Location "C:\MCP-Starter\Sharing-MCPs\04-create\studio-mcp"
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -m unittest discover -s tests
```

**Success check:** the tests end with `OK` (a few are skipped: they need real tools and are opt-in).
They use invented data and tones made inside the tests; nothing is downloaded.

### 2. FFmpeg

Install a build from [ffmpeg.org](https://ffmpeg.org/download.html) and put its `bin` folder on your
PATH. **Success check:** `ffmpeg -version` and `ffprobe -version` both answer in a new terminal.

### 3. The media environment (for timing lyrics)

Make it somewhere outside this package, for example `C:\companion-studio\.venv-media`:

```powershell
py -3.11 -m venv C:\companion-studio\.venv-media
C:\companion-studio\.venv-media\Scripts\python.exe -m pip install --upgrade pip
C:\companion-studio\.venv-media\Scripts\python.exe -m pip install torch==2.11.0 torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cpu
C:\companion-studio\.venv-media\Scripts\python.exe -m pip install -r requirements-media.txt
```

**Success check:**
`C:\companion-studio\.venv-media\Scripts\python.exe -c "import torchaudio, audio_separator, beat_this; print('ok')"`
prints `ok`. The first song you time also downloads the separation model (about 65 MB) into
`STUDIO_HOME/models/audio-separator` and the beat model into beat_this's own cache; after that it runs
offline.

### 4. Node.js and HyperFrames

Install Node.js 22 or newer from [nodejs.org](https://nodejs.org/). HyperFrames is an npm package
([heygen-com/hyperframes](https://github.com/heygen-com/hyperframes), Apache-2.0); the studio runs
the pinned version with `npx --yes hyperframes@0.8.78`, so there is nothing else to install. It
renders in a headless Chrome; to fetch that browser once, ahead of time:

```powershell
npx --yes hyperframes@0.8.78 browser ensure
npx --yes hyperframes@0.8.78 doctor
```

**Success check:** `doctor` shows ✓ beside Node.js, FFmpeg, FFprobe and Chrome. It also lists
optional extras (transcription, voices, a newer version) with ✗ and says "Some checks failed": the
studio needs none of those, and stays on the pinned version it was tested with. The studio switches off
HyperFrames' anonymous telemetry for every run it starts, and never uses its cloud or vision options.

### 5. Your studio folder and settings

Everything the studio writes goes into one folder, `STUDIO_HOME` (default: `companion-studio` in
your home folder), plus the output folder for finished videos. Copy
[studio.config.example.json](studio.config.example.json) to `STUDIO_HOME\studio.config.json` and set
at least `media_python` (step 3's python), and `node_dir` if `node` isn't on your PATH. Then:

```powershell
$env:STUDIO_HOME = "C:\companion-studio"
.\.venv\Scripts\python.exe server.py --check-config
```

**Success check:** `"ready_for_lyric_videos": true`. Each piece says what it is needed for; the two
add-ons say `optional`.

| Setting | Default | What it is |
| --- | --- | --- |
| `music_dirs` | `music` | Folders searched (with their sub-folders) for songs. |
| `song_folders_dirs` | `song-folders` | Each sub-folder is ONE song's home: the song, its lyrics, `references/`, `key_frames/NN_M-SS_what.png`, clips, `beat_map.md`. |
| `output_dir` | `videos` | Where finished videos are copied. |
| `landing` | `finished` | `finished`: whole-song finals go to `output_dir/finished_music_videos/`. `per_song`: to `output_dir/<Song_Title>/`. Other finished clips go to `output_dir/clips/`. Drafts never leave their project. |
| `figures_dir` | `figures` | The figure closet: `<who>/<pose>.png`. |
| `extra_read_dirs` | none | More folders the studio may READ (pictures, clips). It reads nowhere else. |
| `media_python` | none | The media environment's python (step 3). |
| `node_dir`, `hyperframes`, `hyperframes_browser` | PATH, `npx --yes hyperframes@0.8.78`, none | How HyperFrames is started. |
| `font_file` | none | A font file of your own for the lyrics and for words put on a video with `video_dress` (otherwise a system serif for lyrics, and a system sans for `video_dress`). |
| `on_job_done` | none | A command run when any job ends, with the job's `job.json` path added. Use it to wake your companion; nothing runs if it is blank. |

Relative paths are read from `STUDIO_HOME`. Every setting also has an environment variable
(`STUDIO_MUSIC_DIRS`, `STUDIO_OUTPUT_DIR`, ... listed in `studio/config.py`).

### 6. Connect your companion's app

**Claude Code:**

```powershell
claude mcp add studio -e STUDIO_HOME=C:/companion-studio -- C:/MCP-Starter/Sharing-MCPs/04-create/studio-mcp/.venv/Scripts/python.exe -X utf8 C:/MCP-Starter/Sharing-MCPs/04-create/studio-mcp/server.py
```

**Claude Desktop** (Settings, Developer, Edit Config) and most other apps take the same entry as
[mcp-servers.example.json](mcp-servers.example.json):

```json
{
  "mcpServers": {
    "studio": {
      "command": "C:/MCP-Starter/Sharing-MCPs/04-create/studio-mcp/.venv/Scripts/python.exe",
      "args": ["-X", "utf8", "C:/MCP-Starter/Sharing-MCPs/04-create/studio-mcp/server.py"],
      "env": { "STUDIO_HOME": "C:/companion-studio" }
    }
  }
}
```

It also plugs into the collection's chat app, [Anam](../../01-home/ui/README.md): merge the same
entry into its `mcp-servers.json`.

Restart the app. **Success check:** ask your companion to call `studio_status()`; the answer lists
your settings. Over HTTP instead: `python server.py --transport streamable-http --port 8796`, endpoint
`http://127.0.0.1:8796/mcp`.

<p align="center"><img src="../../assets/divider.svg" width="100%" alt=""></p>

## A first walk-through, with the example song

The package carries an invented song, **Paper Boats**: four lines of lyrics, a little beat map, and
a script that makes its audio from nothing.

```powershell
$env:STUDIO_HOME = "C:\companion-studio"
.\.venv\Scripts\python.exe examples\make_example_song.py --speak
```

`--speak` has the Windows speech voice say the four lines over a soft beat (offline, no account),
so the lyric timing has real words to place. Without it the lines are hummed, which is fine for
backdrops and figures but leaves the timing nothing to align. The song lands in
`STUDIO_HOME\song-folders\Paper_Boats\`. Then ask your companion:

1. `song_folder(song="Paper Boats")`: "has: the song, lyrics, a beat map; missing: the timing".
2. `beat_map_read(song="Paper Boats")`: four beats, in the words of the beat map.
3. `song_prepare(song="Paper Boats")`, then `film_render_status(job_id, wait_s=40)` until it says
   done (about a minute; the first time also downloads the separation model). `song_lines` then
   shows four timed lines.
4. `lyric_video_start(song="Paper Boats", title="Paper Boats", backdrop="bars", draft=true,
   figures=["star-happy bounce left"])`, and wait for it the same way (about a minute).
5. `film_look(what="<the job id>", at="2, 6, 10, 15")`: a contact sheet with the words on their pills,
   the bars moving and the example star bouncing beside the words.

When it looks right, render it again with `draft=false`: the final is copied into
`STUDIO_HOME\videos\finished_music_videos\`.

For your own songs: one folder per song in `song-folders`, named like the song (`My_Song`), with the
song and your lyrics (named like the song, `My Song.md`) inside. The best lyrics are the words
**as sung**, every repeat included. Copy [BEAT_MAP_TEMPLATE.md](BEAT_MAP_TEMPLATE.md) in as
`beat_map.md` if you want to plan shots.

## How it behaves

- **Lyrics come from you.** Passed in, or a file in the song's folder, or beside the song. The studio
  places known words in time (forced alignment); it never transcribes or guesses them.
- **Two checks after every timing:** lines that run far longer than their words need, and singing
  with no words on the sheet under it. Both are explained in [LESSONS.md](LESSONS.md).
- **Never overwrites.** A re-cut needs a version (`v2`). Your song folders are only read. A new,
  empty song folder is made only when you ask (`song_folder(make=true)`), and only inside `STUDIO_HOME`.
- **Long work runs as a job** outside the tool call, one heavy job at a time, below normal priority.
  `film_render_status(job_id, wait_s=40)` reads it. A lyric video job is done only when the video exists.
- **Drafts never leave their project**; finals are copied by the landing rule above.
- **Snapshots stay on your computer.** Frames are never sent to an outside vision service.

## Optional add-ons

Each refuses plainly until you set it up, and nothing else changes without it.

- **Camera moves from a still** (DepthFlow + Depth Anything V2 Small):
  [addons/depthflow/README.md](addons/depthflow/README.md). Tested on Windows with an NVIDIA GPU.
  About 1 to 1.5 seconds of work per second of shot once warm.
- **Clawd, alive** (the character from John Heibel's MIT kit ClaudeAnimationBase, acting with the
  kit's own drawn animation): [addons/clawd/README.md](addons/clawd/README.md). About 5 seconds of
  painting per second of animation. You clone the kit yourself; this package ships none of it.

<p align="center"><img src="../../assets/divider.svg" width="100%" alt=""></p>

## Where everything comes from

| Piece | Source | Author | Licence | What the studio uses it for, and how it is boxed in |
| --- | --- | --- | --- | --- |
| HyperFrames 0.8.78 | [github.com/heygen-com/hyperframes](https://github.com/heygen-com/hyperframes), npm `hyperframes` | HeyGen | Apache-2.0 | Checks, snapshots and renders the video pages. Pinned version; telemetry switched off; no cloud, publish or vision options used. |
| GSAP 3.14.2 | [gsap.com](https://gsap.com/standard-license/), loaded from cdn.jsdelivr.net by the page | GreenSock (Webflow) | GSAP Standard No-Charge License (not open source) | The animation timeline in every page. The renderer's browser fetches this one script; nothing else is fetched. |
| torchaudio MMS_FA | [pytorch.org/audio](https://docs.pytorch.org/audio/stable/generated/torchaudio.pipelines.MMS_FA.html) | Meta AI (MMS), PyTorch | torchaudio BSD-2-Clause; **model weights CC-BY-NC 4.0** | Places your known lyrics in time. Never transcribes. Runs in the media environment only. |
| audio-separator 0.47.1 | [github.com/karaokenerds/python-audio-separator](https://github.com/karaokenerds/python-audio-separator) | its contributors | MIT | Separates the voice for timing. Runs in the media environment only. |
| UVR-MDX-NET-Inst_HQ_3 | downloaded by audio-separator on first use | the Ultimate Vocal Remover community | **no licence stated (not verified)** | The separation model. Skipped when a vocal stem sits beside the song. |
| beat_this 1.1.0 | [github.com/CPJKU/beat_this](https://github.com/CPJKU/beat_this) | CPJKU (JKU Linz) | MIT (code) | Finds beats and downbeats, on the CPU. |
| PyTorch 2.11 | [pytorch.org](https://pytorch.org) | PyTorch Foundation | BSD-3-Clause | Runs the two models above. |
| FFmpeg | [ffmpeg.org](https://ffmpeg.org) | the FFmpeg developers | LGPL/GPL (by build) | Reads, cuts, dresses, measures and encodes audio and video. Never overwrites (`-n`). |
| FastMCP | [github.com/jlowin/fastmcp](https://github.com/jlowin/fastmcp) | its contributors | Apache-2.0 | The MCP server. |
| Pillow, NumPy | [python-pillow.org](https://python-pillow.org), [numpy.org](https://numpy.org) | their contributors | MIT-CMU (HPND), BSD-3-Clause | Pictures, palettes, the singing check. |
| DepthFlow 1.0.1 (add-on) | [github.com/BrokenSource/DepthFlow](https://github.com/BrokenSource/DepthFlow), PyPI `depthflow` | Tremeschin / BrokenSource | AGPL-3.0 | Camera moves from a still. Own environment, scrubbed environment, offline, socket guard, one clip per process. |
| Depth Anything V2 Small (add-on) | [huggingface.co/depth-anything/Depth-Anything-V2-Small-hf](https://huggingface.co/depth-anything/Depth-Anything-V2-Small-hf) | Depth Anything team | Apache-2.0 (Base/Large: CC-BY-NC 4.0, refused) | The depth map. Loaded from a local folder only. |
| ClaudeAnimationBase (add-on) | [github.com/JohnHeibel/ClaudeAnimationBase](https://github.com/JohnHeibel/ClaudeAnimationBase) | John Heibel | MIT | Every drawing, emotion and dance of the live character. Read only; never shipped here. |
| Playwright (add-on) | [playwright.dev](https://playwright.dev) | Microsoft | Apache-2.0 | Opens the kit's drawing code in a headless browser; every non-local request is aborted. |

## Not included, and why

These are parts of the private studio this package was drawn from. They were left out because they
depend on things a stranger wouldn't have, or couldn't be made safe and simple in this pass:

- **Remotion renders.** The studio uses HyperFrames only; Remotion needs its own project and licence.
- **Hearing the gaps** (a paid audio-hearing service that suggested what was sung where the sheet had
  no words). It needed an outside paid service; the "singing with no words" check stays.
- **Voices, sound effects and scripts** (an ElevenLabs worker). See the collection's
  [elevenlabs-mcp](../elevenlabs-mcp/README.md).
- **Publishing and sending** (copying a video to a web server, posting it to a chat). Your app does that.
- **Print and sticker tools, portrait checks and the companion app's wake timers.** The wake is
  replaced by the generic `on_job_done` hook.
- **The house's own figures, songs, beat maps and pictures.** The figure closet ships empty except
  for one invented example character (a star) drawn in code by `examples/make_example_figure.py`.

## Files

- `server.py`: the entry point. `studio/`: one module per part (`songs`, `hyperframes`, `assemble`,
  `beats`, `figures`, `cuts`, `dress`, `palette`, `vocabulary`, `tidy`, `jobs`, `config`, and the add-ons
  `depth` and `clawd`). `studio/workers/`: scripts that run in other environments.
- `tests/`: offline tests on invented data (opt-in real-tool tests: `STUDIO_REAL_TOOLS=1`).
- `examples/`: the example song, its beat map, the example figure and the scripts that make them.
- [EXPORT_NOTES.md](EXPORT_NOTES.md): what this package was drawn from and what was checked.

This collection is shared as a gift. Everything you need should be on these pages; HELP.md and
LESSONS.md are there so you never need to ask anyone.

[← Back to Create](../README.md)
