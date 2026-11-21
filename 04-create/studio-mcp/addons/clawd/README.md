# Optional add-on: Clawd, alive

🏠 Runs on your computer. Optional: the rest of the studio, including still figures, works without it.

**Clawd** is the little terracotta character from **ClaudeAnimationBase**, a p5.js + p5.brush kit by
John Heibel that paints him entirely in code (watercolour washes, inked outlines, a table of named
emotions, dances). This add-on lets your companion use the kit's own drawn animation in a video:
he blinks, his face changes with an anticipation squint, a take and a settle, his arms move, and he
dances the kit's dances on the song's real beats.

| Piece | Source | Author | Licence | What it is for here |
| --- | --- | --- | --- | --- |
| ClaudeAnimationBase | https://github.com/JohnHeibel/ClaudeAnimationBase | John Heibel | MIT | Every drawing, emotion and dance of the character. You clone it yourself; this package ships none of it. |
| p5.js and p5.brush | installed by the kit's own `package.json` (p5 2.3.3, p5.brush 2.2.3 in its lockfile at the tested commit) | their authors | see each package | The kit's drawing libraries. |
| Playwright + a Chromium build | https://playwright.dev | Microsoft | Apache-2.0 | Opens the kit's drawing code in a headless browser. |
| ffmpeg | https://ffmpeg.org | the FFmpeg developers | LGPL/GPL (depends on the build) | Encodes the drawings as a VP9 WebM with transparency. |

**Tested commit:** `0ac8bf2b31942376cb6b8c4074715595d512acd2`. Tested only on Windows 11 with an
NVIDIA laptop GPU, a Playwright 1.62 pre-release build (1.62.0 is the nearest stable release, used
in the steps below) and Node 22.

What this package ships for it, all our own code: the driver
`studio/workers/clawd_alive_render.mjs`, the harness `studio/clawd.py` (the `clawd_clip` tool and
`alive` figures), and `make_clawd_poses.mjs` here (still poses for the figure closet). Read them
before you run them.

## How it is boxed in

- The kit's files are only **read**: our page loads its `p5.min.js`, `p5.brush.js`, `src/core.js`
  and `src/clawd.js` as script tags. Nothing is written inside the kit, and none of its own node
  scripts run. Its studio page is never opened (it asks a web font service for a font).
- Every request from the page that is not a local file is **aborted**: nothing leaves the computer.
- The driver is started with a **scrubbed environment** (PATH and what the system, Chrome and ffmpeg
  need; no keys or tokens).
- The studio never clones, installs, updates or downloads anything for this add-on. Each missing
  piece is refused in one sentence, and the still figures keep working.

## Setup

You need Node 22 or newer, git, ffmpeg on PATH, and Playwright with a Chromium build.

### 1. Clone the kit yourself, at the tested commit, and read it

```powershell
git clone https://github.com/JohnHeibel/ClaudeAnimationBase C:\Tools\ClaudeAnimationBase
cd C:\Tools\ClaudeAnimationBase
git checkout 0ac8bf2b31942376cb6b8c4074715595d512acd2
```

Read its `README`, `package.json`, `package-lock.json`, `src/core.js` and `src/clawd.js` before you
install anything. At the tested commit the kit had three dependencies (`p5`, `p5.brush`,
`puppeteer-core`) and no install scripts.

### 2. Install its packages without running install scripts

```powershell
npm ci --ignore-scripts --no-audit --no-fund
```

Success check: `node_modules\p5\lib\p5.min.js` and `node_modules\p5.brush\dist\p5.brush.js` exist.

### 3. Playwright and a Chromium

In a separate folder (not inside the kit, not inside this package):

```powershell
mkdir C:\Tools\clawd-browser; cd C:\Tools\clawd-browser
npm init -y
npm install playwright@1.62.0
npx playwright install chromium
```

`npx playwright install chromium` prints where it put the browser (on Windows under
`%LOCALAPPDATA%\ms-playwright\chromium-<build>\chrome-win64\chrome.exe`). Any recent Chrome or
Chromium executable works too.

Success check: the Playwright package folder holds a `package.json`, and the Chromium executable exists.

### 4. Point the studio at them

In `STUDIO_HOME/studio.config.json`:

```json
{
  "clawd_kit": "C:/Tools/ClaudeAnimationBase",
  "clawd_playwright": "C:/Tools/clawd-browser/node_modules/playwright",
  "clawd_chromium": "REPLACE-with-the-chrome.exe-path-that-playwright-install-printed"
}
```

(or `STUDIO_CLAWD_KIT`, `STUDIO_CLAWD_PLAYWRIGHT`, `STUDIO_CLAWD_CHROMIUM`). If node is not on PATH,
set `node_dir` too.

Success check: `python server.py --check-config` shows `"clawd_kit": {"ready": true, ...}`, and
`studio_vocabulary(about="clawd")` says the emotions were read from the installed kit.

### 5. A first clip

`clawd_clip(acting="bounce: happy, 0:03 surprised, 0:05 love", seconds=8)`. It is a draft by
default. Read it with `film_render_status(job_id, wait_s=40)`, then `film_look` the video.

In a lyric video, add the word `alive` to a clawd figure:
`figures=["clawd-happy alive dance right small"]`, or with emotions over time after a colon:
`figures=["clawd alive bounce right from 0:20: happy, 0:41 excited, 1:10 sleepy"]`.

## Still poses for the figure closet (optional)

`make_clawd_poses.mjs` paints Clawd once per emotion (plus idle, wave, four views and three hats)
as trimmed, same-scale transparent PNGs. Read the script first, then:

```powershell
node make_clawd_poses.mjs --kit=C:/Tools/ClaudeAnimationBase --out=<your figure closet>/clawd --playwright=C:/Tools/clawd-browser/node_modules/playwright --chrome=<the Chromium executable>
```

It never overwrites a PNG. `--test` runs only the transparency check. The PNGs are renders of the
kit's code: keep the kit's MIT licence beside them if they travel.

## What it costs, and its limits

- About **5 seconds of painting per second of animation** (0.35-0.5 s per drawing, 12 drawings a
  second, whatever his size). A 3-minute song is about a quarter of an hour of painting, in the
  job's background. The same acting at the same size is painted once and cached under
  `STUDIO_HOME/clawd_cache/`.
- One alive figure paints at most 5 minutes of animation; give him `from` and `to` for more.
  `music_video_assemble` refuses alive figures (it builds inside the tool call).
- **Tell Chrome to use the fast GPU.** The driver asks for the high-performance GPU; without that, a
  laptop's browser may take the integrated GPU at about twice the cost. On Windows you can also set
  the Chromium executable to "High performance" in Settings, System, Display, Graphics.
- **Transparency is recovered, not painted.** The brush library cannot paint on a transparent
  canvas (it leaves white speckles and hard edges), so each drawing is painted twice, on white and
  on black, and the alpha is solved per pixel. Two cleanups follow, because a faint watercolour
  wash that is invisible on paper hangs over a dark backdrop as a pale ghost: the faintest wash is
  dropped, and so is a see-through pale wash. The cost: the idea bulb keeps its rays but loses most
  of its soft glow. A faint darker wedge can still show between his legs in a few rotated frames.
- Downbeats are assumed four beats apart. Some emotes are dark ink and almost disappear on very
  dark backdrops.
- A beat lands within half a drawing (1/24 s) of where it falls: the mapping from the song's beats
  to the kit's clock is exact at every beat, so there is no drift over a whole song.
