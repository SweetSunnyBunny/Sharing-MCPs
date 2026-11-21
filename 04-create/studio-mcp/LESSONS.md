# Lessons we learned the hard way

These are the things that cost us days. Each one is now built into the studio, but knowing *why*
will help you and your companion when you build on it, or when something looks wrong.

## Words and timing

**Align the lyrics you know. Never transcribe.**
Speech-to-text on a sung vocal mishears words, invents some and drops others, and the mistakes
land on screen in front of the person who wrote the song. The studio only ever *places* words it
is given (forced alignment with torchaudio's MMS_FA). The lyrics always come from the person:
passed in, or a file in the song's folder or beside the song. If there are none, the studio stops
and asks. It never guesses.

**Read the voice, not the whole mix.**
Alignment is far better on a vocal-only track. The studio separates the voice first (or uses a
vocal stem that is already beside the song) and aligns on that.

**Chunk the acoustic model, align once.**
A whole song in one pass of the acoustic model needs far more memory than a chorus does. The
model reads the vocal in 30-second pieces; the pieces are joined, and the words are aligned
**once** across the whole joined result. Aligning each piece separately would cut words in half at
the seams and lose the order of repeated lines.

**The take sings more than the sheet.**
A generated or improvised take often sings an extra chorus, a hook three times, or a held note
the sheet doesn't show. The aligner can only place words it is given, so it stretches sheet lines
over singing it has no words for: a line sits on screen for twenty seconds, or the next words
arrive late. Two checks run after every timing:

- *A stretched line*: one that runs over 4 seconds AND slower than both 0.9 seconds a word and
  2.5 times the song's own median pace. Lines heard poorly (cover under 0.6) are listed too.
  On screen such a line keeps its start but is shown for about 0.6 seconds a word, so it doesn't
  sit frozen over singing it doesn't match.
- *Singing with no words under it*: stretches of 6 seconds or more where the vocal has voice
  (within 12 dB of its loud level, more than 60% of the time) but the aligned words cover almost
  none of it (15% or less; each aligned word counts for at most 2 seconds). These are almost
  always repeats missing from the sheet.

The cure for both is the same: the lyrics **as sung**, every repeat included, then time it again.
New words time the song again by themselves; the separated voice is kept, so it is quick.

**Let a person place a line by ear, and then trust them.**
Sometimes a word is held for three seconds and no sheet will fix the timing. `song_line_set`
takes the start and end the person hears. That line is marked as placed by ear and the checks
never flag it again: it is never called stretched, and its whole span counts as sung. The
aligner's own first times are kept on the line, and one backup of the file (the newest) is kept
beside it. A song with a hand-placed line is never re-timed over the top without `redo=true`.

**Not every report is a problem.**
Soft humming at the end of a song shows up as "singing with no words". That is true, and it is
fine. Write a note beside the timing saying so, and the report quotes your note next time, so
nobody asks again.

## Pages that render frame by frame

HyperFrames renders a page by seeking it to each frame's time. Everything follows from that.

**Every frame is a pure function of time.**
No random numbers, no clock, no live audio, no "on update" callbacks that remember the last frame.
Seek to 1:23.4 forwards or backwards and the page must look exactly the same. The backdrops are
driven only by data written into the page (the song's beats, downbeats and a loudness envelope
measured once, ten values a second).

**Never tween a CSS filter string.**
Animating `filter: "blur(4px) brightness(1.2)"` between two strings makes the browser interpolate
text, and some frames come out as a flash of white or grey. Put the number in a CSS variable and
animate the number.

**Never one tween per audio sample (or per beat).**
A four-minute song has thousands of beats and tens of thousands of loudness values. One tween
each makes a page that takes minutes to load and seconds to seek. Instead, each moving property
is ONE tween across the whole film, whose easing function reads the beat list or the envelope.
A figure has about ten tweens however long the song is.

## Figures

**Wide figures need width-bounded sizes, and their own slots.**
A size word means a person-shaped box: a height AND a width. A tall figure fills the height; a
wide mascot fills the width and stands shorter, never the same height. Two or more figures get
equal slots across the frame with a small gap, and each shrinks to fit its slot, so in a narrow
vertical frame they never stand on top of each other. Check every frame of every move, not just
the resting pose: a sway tilts the top out, a spin mirrors the picture, a hop lifts it.

**Paint twice, on white and on black, to recover transparency.**
Some brushes (watercolour libraries among them) cannot paint onto a transparent canvas. Paint
each drawing once on white and once on black: where the two agree the pixel is solid; how much
they differ tells you its transparency, and its colour can be recovered exactly. Then drop the
faintest wash, and a pale see-through wash, which shows as a ghost on a dark background.

## Dressing a video with FFmpeg

**Never put a person's words inside a filter string.**
A filter's settings pass through two layers of quoting, so an apostrophe, a colon or a comma in the
words (or a Windows path's drive colon) cuts a setting short, and drawtext reads `%{...}` as a
placeholder. Write the words to a UTF-8 file, pass it as `textfile=` with `expansion=none`, and
escape every path for the filter. Then any words at all are drawn exactly as written.

**Always give drawtext a font file.**
Without one it asks fontconfig, and a Windows build without a fontconfig setup crashed with no
message rather than fall back. A font also rarely has every character, so draw each character in
the first font that has it, and lead with a plain sans: a font chosen because it was the only one
with every character drew the other alphabets wide and spaced.

**Measure grain after the encode, not before.**
x264 smooths noise away as it compresses: a grain that looked right before the encode kept only
about 40% of its strength after it. `-tune grain` kept about 75%, and a bitrate ceiling stops the
file growing without limit.

**Slow moves need sub-pixel motion.**
FFmpeg's zoompan moves by whole pixels, so a slow Ken Burns pan steps unevenly (1.5, 2.5, 1.5 pixels
where the ease wanted 2.4) and a zoom breathes, even on a canvas three times the size. Moving a
sub-pixel window (the perspective filter, bicubic) along an eased path follows the curve. Look at the
motion frame by frame, not only at single frames: each frame of a stepping pan looks fine.

## Camera moves from a still (the optional DepthFlow add-on)

**Parallax breaks at edges, not at faces.**
A depth camera move smears where a near object meets a far wall: leaves against the sky, the
edge of a window frame. Faces and smooth shapes hold up well. Many thin edges (a plant) smear
more than one big one. We could not find a cheap way to warn about it in advance, so look.

**Travelling costs sharpness.**
A move from one place in the picture to another crops in, so the frame is upscaled. Under about
1.6 times it reads as soft but fine; the studio warns from 1.6 times and refuses past 2.1 times.
A vertical frame from a landscape picture crops so far that a travel is refused outright (the
renderer would otherwise show a mirrored copy of the picture).

## Outside code

**Read outside code before you run it, and box it in.**
Every outside tool the studio runs was read first. The ones that can reach the network or run
code from files are boxed in: an environment built from nothing (no keys or tokens carried
over), offline flags, a socket guard that refuses every connection, a fixed model by its local
folder, no shared caches that store executable data, one job per process, and a time limit.
When a tool's own convenience command does more than you need (runs every script in a folder,
downloads a sample picture when given none), use the narrow path instead.
