"""Time one whole song: beats, downbeats, and a time for every word of KNOWN lyrics.

Runs in the separate MEDIA virtual environment (torch, torchaudio, audio-separator, beat_this),
never in the server's own Python. The studio starts it like this:

    <media python> -X utf8 song_prepare_worker.py SONG --lyrics lyrics_sung.txt --out-dir DIR
        [--vocal vocal.wav] [--beat-checkpoint final0] [--model-dir DIR]

and it writes DIR/timing.json. It imports nothing from the studio package on purpose.

What it does, in order:
1. The voice on its own. A vocal stem passed with --vocal is used as it is. Otherwise
   audio-separator splits the song with the UVR-MDX-NET-Inst_HQ_3 model. The FIRST run downloads
   that model (about 65 MB) into --model-dir; after that it runs offline. Stems already in
   DIR/stems from an earlier run are reused, so re-timing with new words is quick.
2. Beats and downbeats with beat_this (on the CPU). Its checkpoint ("final0") is fetched by
   beat_this itself on first use and cached; a path to a local .ckpt works too.
3. Forced alignment with torchaudio's MMS_FA: the words we were GIVEN are placed in time.
   It never transcribes. A whole song in one model pass needs far more memory than a chorus,
   so the acoustic model reads the vocal in 30-second pieces, the pieces are joined, and the
   words are aligned ONCE across the joined result (aligning each piece on its own would need to
   know which words fall in which piece, which is exactly what we don't know yet).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

CHUNK_SECONDS = 30
SEPARATOR_MODEL = "UVR-MDX-NET-Inst_HQ_3.onnx"


def below_normal_priority() -> None:
    """Run gently: a long CPU separation should never starve the rest of the computer.
    Child processes (the separator's workers, ffmpeg) inherit this."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x00004000)
        else:
            os.nice(10)
    except Exception:
        pass


def words_for_mms(lyrics: str) -> list[str]:
    """MMS_FA's English tokenizer accepts lowercase a-z and apostrophes; hyphens split words."""
    cleaned = re.sub(r"[^a-z'\s-]", " ", lyrics.lower().replace("’", "'")).replace("-", " ")
    return [w.strip("'") for w in cleaned.split() if w.strip("'")]


def separate_stems(audio: Path, output_dir: Path, model_dir: Path) -> list[Path]:
    from audio_separator.separator import Separator

    cached = sorted(output_dir.glob(f"{audio.stem}_*{Path(SEPARATOR_MODEL).stem}.wav"))
    if len(cached) == 2:
        return cached
    separator = Separator(
        log_level=20, model_file_dir=str(model_dir), output_dir=str(output_dir), output_format="WAV",
        mdx_params={"hop_length": 1024, "segment_size": 256, "overlap": 0.25, "batch_size": 1,
                    "enable_denoise": False},
    )
    separator.load_model(SEPARATOR_MODEL)
    return [output_dir / Path(name).name for name in separator.separate(str(audio))]


def find_beats(audio: Path, checkpoint: str) -> tuple[list[float], list[float]]:
    from beat_this.inference import File2Beats

    beats, downbeats = File2Beats(checkpoint_path=checkpoint, device="cpu", float16=False, dbn=False)(str(audio))
    return [round(float(b), 3) for b in beats], [round(float(d), 3) for d in downbeats]


def align_whole_song(vocal: Path, lyrics: str) -> list[dict]:
    import soundfile as sf
    import torch
    import torchaudio

    bundle = torchaudio.pipelines.MMS_FA
    samples, sample_rate = sf.read(str(vocal), always_2d=True, dtype="float32")
    waveform = torch.from_numpy(samples).mean(dim=1).unsqueeze(0)
    if sample_rate != bundle.sample_rate:
        waveform = torchaudio.functional.resample(waveform, sample_rate, bundle.sample_rate)
    words = words_for_mms(lyrics)
    if not words:
        raise ValueError("The lyrics hold no words the aligner can read (it reads a-z and apostrophes).")
    model = bundle.get_model(with_star=False).eval()
    step = CHUNK_SECONDS * bundle.sample_rate
    pieces = []
    with torch.inference_mode():
        for start in range(0, waveform.size(1), step):
            piece = waveform[:, start:start + step]
            if piece.size(1) < 400:          # under 25 ms: shorter than the model's first window
                continue
            emission, _ = model(piece)
            pieces.append(emission)
            print(f"[worker] heard {min(start + step, waveform.size(1)) / bundle.sample_rate:.0f}s", flush=True)
    emission = torch.cat(pieces, dim=1)
    spans_per_word = bundle.get_aligner()(emission[0], bundle.get_tokenizer()(words))
    seconds_per_frame = waveform.size(1) / emission.size(1) / bundle.sample_rate
    out = []
    for word, spans in zip(words, spans_per_word, strict=True):
        out.append({"word": word,
                    "start": round(spans[0].start * seconds_per_frame, 3),
                    "end": round(spans[-1].end * seconds_per_frame, 3),
                    "score": round(sum(float(s.score) for s in spans) / len(spans), 4)})
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Beats and word timing for one whole song.")
    parser.add_argument("audio", type=Path)
    parser.add_argument("--lyrics", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--vocal", type=Path, default=None, help="A vocal-only file. Skips separation.")
    parser.add_argument("--beat-checkpoint", default="final0")
    parser.add_argument("--model-dir", type=Path, required=True)
    args = parser.parse_args()
    below_normal_priority()

    audio, out_dir = args.audio.resolve(), args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    took = {}

    t0 = time.monotonic()
    if args.vocal:
        vocal, stems, vocal_from = args.vocal.resolve(), [], "a vocal stem that was already there"
    else:
        stems_dir = out_dir / "stems"
        stems_dir.mkdir(exist_ok=True)
        model_dir = args.model_dir.resolve()
        model_dir.mkdir(parents=True, exist_ok=True)
        reused = len(list(stems_dir.glob(f"{audio.stem}_*{Path(SEPARATOR_MODEL).stem}.wav"))) == 2
        stems = separate_stems(audio, stems_dir, model_dir)
        vocal = next((p for p in stems if "vocal" in p.name.lower()), None)
        if vocal is None:
            raise RuntimeError(f"The separator returned no vocal stem: {stems}")
        vocal_from = "separated earlier, reused" if reused else "separated here"
    took["stems_s"] = round(time.monotonic() - t0, 1)
    print(f"[worker] vocal: {vocal.name} ({vocal_from})", flush=True)

    t0 = time.monotonic()
    beats, downbeats = find_beats(audio, args.beat_checkpoint)
    took["beats_s"] = round(time.monotonic() - t0, 1)
    print(f"[worker] {len(beats)} beats, {len(downbeats)} downbeats", flush=True)

    t0 = time.monotonic()
    timings = align_whole_song(vocal, args.lyrics.read_text(encoding="utf-8"))
    took["align_s"] = round(time.monotonic() - t0, 1)

    report = {
        "source": str(audio), "lyrics": str(args.lyrics.resolve()), "vocal": str(vocal),
        "vocal_from": vocal_from, "stems": [str(Path(p).resolve()) for p in stems],
        "downbeats": downbeats, "beats": beats, "word_timings": timings, "took": took,
        "notes": {"alignment": "MMS_FA aligned the words it was given; it did not transcribe.",
                  "device": "CPU", "chunk_seconds": CHUNK_SECONDS},
    }
    (out_dir / "timing.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "words": len(timings), "took": took}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
