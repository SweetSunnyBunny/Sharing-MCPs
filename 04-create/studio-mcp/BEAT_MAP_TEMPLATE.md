# Beat map template

A beat map is your shot plan for one song: what you want to SEE at each moment.
Copy this file into the song's folder as `beat_map.md`, fill in the rows (a phone notes app is
fine), and your companion reads it with `beat_map_read(song)`.

The words you write are kept exactly as you wrote them. They describe what is on screen; the
studio never treats them as lyrics and never suggests putting them on screen.

| Start | End | Scene | Notes |
|---|---|---|---|
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |
| | | | |

## How it is read

- **Times:** `0:44`, `00:44`, `1:05.5`, or plain seconds (`44`). `0.44` (what phone autocorrect
  often makes of `0:44`) is read as 0:44, and the reply says so (`read_as`).
- **Empty rows are skipped.** Leave as many as you like.
- **A row with only a Scene** (for example `CHORUS`) is a heading for the rows under it.
- **Times but no Scene** is reported as "not written yet", so you can see the holes.
- **A Start with no End** runs until the next row's Start; the last one runs to the end of the
  song once the song's length is known (`end_assumed`).
- **A row with an End but no Start**, or a time that isn't a time, is quoted back to you under
  `unread`, with why, so nothing you wrote is silently dropped.
- **Gaps** of more than one second with no row, and **overlaps** between rows, are reported.
  Overlaps are left exactly as you wrote them: which shot wins is your call.
- **Key frames:** pictures in the song folder's `key_frames/` named `NN_M-SS_what.png`
  (a number, then the time in the song, then a few words, for example `03_0-09_boat_on_stream.png`)
  are matched to the beat whose time they fall in.
- Stray spaces, a trailing dash, a missing first or last `|`, and a table without its `|---|` row
  are all still read.
- **A row broken by Enter** in the middle of its Scene (the rest of the sentence on the next line,
  with no time) is joined back onto its beat with one space when that is certain: the line closes
  a quotation left open above, or the row above has no closing `|` and this line carries the rest
  of the bars, or it starts in lower case under a Scene that stops on "and", "the", a comma. The
  reply lists it under `joined`. A short line that could be a heading stays a heading, and
  anything uncertain is quoted under `unread` instead. Your file is never changed.

You can also write a beat map as plain lines instead of a table, one beat a line:

```
0:00 - 0:04 A kitchen table at sunrise
- 0:04 - 0:09 - Hands fold the paper into a boat
Chorus
0:09 - 0:14 The boat set down on a stream
0:14 A line of paper boats under a little bridge
```

A single time (the last line above) runs until the next beat, or to the end of the song.
