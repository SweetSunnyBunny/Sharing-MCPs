"""Make the invented example song "Paper Boats" so you can try the studio before using your own music.

    python examples/make_example_song.py                 # a 20-second beat bed with hummed lines
    python examples/make_example_song.py --speak         # the four lines SPOKEN over the bed (Windows only)
    python examples/make_example_song.py --dest D:/somewhere/Paper_Boats

By default it makes a song folder inside your studio: STUDIO_HOME/song-folders/Paper_Boats/, with
    Paper Boats.wav   the song (made here, from nothing)
    Paper Boats.md    its lyrics (copied from examples/paper-boats/)
    beat_map.md       a little shot plan (copied from examples/paper-boats/)
It never overwrites: an existing file is left as it is and reported.

The beat bed is a soft kick on every beat at 96 BPM with a quiet chord, made with Python's own
`wave` module. Without --speak, each lyric line is a hummed tone, enough for beats, backdrops and
figures, but there are no words in it for the lyric timing to find.

--speak uses the speech voice built into Windows (System.Speech, offline, no account) to say each
line at its place in the song, so the lyric timing has real words to align. On macOS or Linux
leave it out, or record yourself saying the four lines and save it as "Paper Boats.wav" instead.
"""

from __future__ import annotations

import argparse
import array
import math
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
RATE = 16000
BPM = 96.0
SECONDS = 20.0
# where each line starts, in seconds (the lyric sheet's four sung lines, in order)
LINE_STARTS = (1.2, 5.2, 9.8, 14.4)


def lyric_lines() -> list[str]:
    text = (HERE / "paper-boats" / "Paper Boats.md").read_text(encoding="utf-8")
    return [s.strip() for s in text.splitlines() if s.strip() and not s.strip().startswith("[")]


def bed() -> array.array:
    n = int(SECONDS * RATE)
    beat = 60.0 / BPM
    out = array.array("h", [0]) * n
    chord = (220.0, 277.18, 329.63)
    for i in range(n):
        t = i / RATE
        since = t % beat
        x = 0.0
        if since < 0.12:                                   # a soft kick: a falling sine
            f = 120 - 500 * since
            x += 0.55 * math.exp(-since * 28) * math.sin(2 * math.pi * f * since)
        swell = 0.5 + 0.5 * math.sin(2 * math.pi * t / (beat * 8))
        x += 0.05 * swell * sum(math.sin(2 * math.pi * f * t) for f in chord) / len(chord)
        out[i] = int(max(-1.0, min(1.0, x)) * 32767)
    return out


def hum(seconds: float) -> array.array:
    n = int(seconds * RATE)
    out = array.array("h", [0]) * n
    for i in range(n):
        t = i / RATE
        env = min(1.0, t / 0.08, (seconds - t) / 0.15)
        x = 0.35 * env * (math.sin(2 * math.pi * 196 * t) + 0.4 * math.sin(2 * math.pi * 392 * t))
        out[i] = int(max(-1.0, min(1.0, x)) * 32767)
    return out


def spoken(line: str, work: Path, n: int) -> array.array:
    """Say one line with the Windows speech voice into a 16 kHz mono wav, and read it back."""
    if sys.platform != "win32":
        raise SystemExit("--speak uses the Windows speech voice. On macOS or Linux, record the lines yourself.")
    text_file = work / f"line{n}.txt"
    wav_file = work / f"line{n}.wav"
    script = work / f"say{n}.ps1"
    text_file.write_text(line, encoding="utf-8")
    script.write_text(
        "Add-Type -AssemblyName System.Speech\n"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer\n"
        "$s.Rate = -2\n"
        "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo("
        f"{RATE}, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, "
        "[System.Speech.AudioFormat.AudioChannel]::Mono)\n"
        f"$s.SetOutputToWaveFile('{wav_file}', $fmt)\n"
        f"$s.Speak([IO.File]::ReadAllText('{text_file}', [Text.Encoding]::UTF8))\n"
        "$s.Dispose()\n", encoding="utf-8")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                   check=True, capture_output=True)
    with wave.open(str(wav_file), "rb") as w:
        if w.getframerate() != RATE or w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise SystemExit("The speech voice gave an unexpected format.")
        data = array.array("h")
        data.frombytes(w.readframes(w.getnframes()))
    return data


def mix_into(song: array.array, part: array.array, at: float, gain: float = 1.0) -> None:
    start = int(at * RATE)
    for k, v in enumerate(part):
        i = start + k
        if i >= len(song):
            break
        song[i] = int(max(-32767, min(32767, song[i] + v * gain)))


def default_dest() -> Path:
    home = os.environ.get("STUDIO_HOME", "").strip().strip('"')
    root = Path(home).expanduser() if home else Path.home() / "companion-studio"
    return root / "song-folders" / "Paper_Boats"


def main() -> int:
    parser = argparse.ArgumentParser(description="Make the invented example song Paper Boats.")
    parser.add_argument("--speak", action="store_true", help="speak the lines with the Windows voice")
    parser.add_argument("--dest", type=Path, default=None, help="the song folder to make (default: in STUDIO_HOME)")
    args = parser.parse_args()
    dest = (args.dest or default_dest()).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    made, kept = [], []

    song_path = dest / "Paper Boats.wav"
    if song_path.exists():
        kept.append(song_path.name)
    else:
        song = bed()
        lines = lyric_lines()
        with tempfile.TemporaryDirectory() as tmp:
            for n, (line, at) in enumerate(zip(lines, LINE_STARTS)):
                part = spoken(line, Path(tmp), n) if args.speak else hum(3.2)
                mix_into(song, part, at, 0.9)
        with wave.open(str(song_path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(song.tobytes())
        made.append(song_path.name)

    for name in ("Paper Boats.md", "beat_map.md"):
        target = dest / name
        if target.exists():
            kept.append(name)
        else:
            shutil.copy2(HERE / "paper-boats" / name, target)
            made.append(name)
    print(f"Song folder: {dest}")
    print("made: " + (", ".join(made) or "nothing new"))
    if kept:
        print("already there, left as they were: " + ", ".join(kept))
    print("spoken words: yes" if args.speak and "Paper Boats.wav" in made else
          "spoken words: no (hummed lines; pass --speak on Windows for words the timing can align)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
