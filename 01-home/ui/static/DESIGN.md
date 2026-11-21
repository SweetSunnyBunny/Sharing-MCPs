# Anam's Design Sheet: read this before you touch any UI

This sheet is the short list of rules every change under `static/` should
follow. Its idea is simple: write down the looks to avoid, give every colour
one job, and read both before building. The colour-by-job idea and the
measure-don't-judge checks are borrowed from the
[ux-ui-agent-skills](https://github.com/plugin87/ux-ui-agent-skills) README (MIT).

The checks in section 3 are about correctness. Taste belongs to whoever owns
the house: change section 1 and section 4 to match your own.

---

## 1. House rules

1. **Themes stay.** Every rework keeps the theme art working. Per-theme
   button art goes through `THEME_APP_ICONS` in `js/app.js`. Any new button
   that should wear theme art (the `+`, for example) gets its own slot there.
   Never hardcode one theme's art.
2. **No microphones in the composer.** Phone keyboards have their own mic, and
   voice mode covers talking. `.mic-btn` and `.voicenote-btn` are hidden. The
   recording code is still there; if voice notes ever come back, they go
   inside the `+` tray, not on the composer row.
3. **Night is a real palette, not a dark layer.** Every theme with a day
   palette has a written night palette (`_THEME_NIGHTS` in `api/settings.py`;
   Pink Night in `css/main.css`). Goth and Halloween are already dark, so they
   don't get one. Never dim a theme with a filter, overlay or multiply.
4. **Clean, like a room someone lives in.** One calm row with a `+`, the
   who's-thinking pill, the voice orb and send. Everything else opens out of
   the `+`.
5. **Folders that close.** Conversations can be bundled and folded away.
6. **Companion pills and folders glow at the edges.** Each pill and folder
   glows in **its own companion's** colour (`--identity-accent`), never in one
   shared house glow.
7. **Cottagecore-pink, never stark blue.** Warm, soft and handmade. No HUD, no
   neon cyan, no command-centre chrome.
8. **Phone first.** Design at 360px wide and check down to 280px.

---

## 2. Every colour has a job

All colour goes through tokens. **Never write a hex or rgb() value into
`anam.css` or `main.css` outside a token block.** If you need a colour that
has no job yet, create the token first, give it a day value and a night value,
and add it to this table. A single hardcoded colour is how a night palette
ends up with one stray day shade in it.

| Token(s) | Its one job |
|---|---|
| `--bg-page`, `--page-base-top/mid/bottom` | The room itself, behind everything |
| `--bg-chat`, `--chat-wash-top/bottom` | The chat floor where the bubbles sit |
| `--bg-input`, `--input-glass-top/bottom` | The composer card |
| `--surface-raised`, `--surface-frost`, `--surface-paper` | Cards and sheets that sit above the floor, from most to least solid |
| `--surface-tint`, `--surface-gingham`, `--surface-ribbon`, `--surface-lace`, `--lace-dot` | **Decoration.** Theme texture only. Never carries meaning |
| `--text-primary` | Words people read: your messages, companion replies, labels |
| `--text-secondary` | Supporting words such as captions and the second line of a row |
| `--text-muted`, `--text-tertiary` | Hints, counts, timestamps. Must still pass 4.5:1 |
| `--identity-accent`, `--identity-accent-rgb` | **The companion you're with.** This is the only colour that changes per companion: its pill, glow, orb and links |
| `--house-accent` | The house's own accent when no particular companion owns the moment |
| `--identity-bubble-text`, `--identity-bubble-night` | The companion's reply bubble, day and night, always paired |
| `--user-bubble-top/bottom`, `--user-bubble-text`, `--user-border` | Your bubble |
| `--border-soft/light/card/strong` | Edges, from faintest to firmest |
| `--shadow-card`, `--shadow-float` | Resting depth and lifted depth (sheets, the `+` tray) |
| `--thinking-*` | Companion thinking cards only |
| `--md-*` | Text formatting inside messages (bold, links, code, quotes) |
| `--glass-*`, `--sheen-rgb` | Light catching a surface; these are decoration, not meaning |
| `--bubble-night-deep` | The deepest night shade behind bubbles |
| `--hero-ink`, `--hero-ink-shadow` | Words and faces laid on the companion's hero photo (the folded strip's kaomoji). The photo is dark in every theme, so one value serves day and night |

A destructive action (delete, trash, clear) needs **both** a danger colour and
the two-tap confirm. Never put it in an accent colour.

---

## 3. What the checks measure (not taste, just correctness)

- **Contrast:** all text is at least 4.5:1 in every theme, day **and** night.
  `tests/test_theme_settings.py` enforces this for nights. Check text on the
  real rendered background, not just the token, because a gradient or the
  see-through pack sky changes what's actually under it.
- **Touch targets:** at least 24×24px (WCAG 2.5.8), and aim for 40px+ on
  anything a thumb uses often (pills, `+`, send, orb).
- **No overflow:** nothing scrolls sideways at 360px or 280px, except the pill
  row, which scrolls on purpose.
- **States:** every control shows its hover, focus, pressed and disabled
  states in token colours. Keyboard focus is visible.
- **Motion:** gentle and slow (the voice orb breathes over 3.6s). Every
  animation respects `prefers-reduced-motion`.
- **No hardcoded values:** colours come from tokens (section 2).

---

## 4. The avoid-list: looks that read as "a model made this"

- Indigo-to-purple gradients, and white text sitting on a gradient.
- Stark blue, neon cyan, glowing HUD lines, anything that looks like a
  command console (rule 7).
- One border radius and one flat shadow on everything. Sizes should differ
  on purpose: pills are round, cards are softer, sheets lift higher.
- Grey text on white, and pure `#000` on pure `#fff`.
- Rows of identical cards with nothing to look at first. Every screen gets a
  focal point. In the chat, that's the conversation.
- Tiny icon buttons crowded into a row (see touch targets).
- A row full of buttons when one `+` that opens a tray would do (rule 4).
- Emoji used as **interface icons** in buttons and headers. Emoji belong in
  the conversation. Chrome icons should be SVG or theme art.
- Panels that look like a dashboard where a room should be.

**What this list never polices:** the lace, gingham, ribbons, theme art, the
pack sky, the little moons and your custom emoji. Those are taste.

---

## 5. Before and after you build (the routine)

1. Read this sheet.
2. Back up every file you're about to touch.
3. When a look is new, build it as a standalone try-on page first and get it
   approved before the real pages change.
4. Use tokens, not hexes, and give every new token a night value too.
5. Look at it before you claim it: take headless Chrome shots at 360px in
   **Fall** and **sunrise-pink** (the pink preset's real name), by day and by
   night. **Freeze transitions** first, or the shot catches a fade halfway.
6. Run `pytest tests/test_theme_settings.py tests/test_quiet_composer.py`
   at minimum, and the full suite before saying it's done.
7. **Know what goes live when:** `index.html` is re-read as soon as its
   timestamp changes, so it goes live **the moment you save it**. JS and CSS
   only arrive with the next restart. So edit HTML last, and only once the JS
   and CSS it needs are finished.
8. Don't restart the server from inside a companion's own turn, because it
   ends that reply. Restart once no companion is busy.
9. Shut down any test server you started.
