"""Time one whole song for a lyric video: beats, downbeats, and a time for every known word.

Runs in the MEDIA venv (see tools/requirements-media.txt), started by services/studio_hands.py:
    python.exe -X utf8 tools/song_prepare_worker.py SONG --lyrics lyrics.txt --out-dir DIR [--vocal vocal.wav]

Writes DIR/timing.json in the same shape as tools/lyric_pipeline_probe.py's report, so
anything that reads the probe's report reads this unchanged.

Why this is not just the probe: the probe aligns one short clip in a single model pass.
A whole song in one pass needs far more memory than a chorus does, so here the acoustic
model reads the vocal in 30-second pieces, the pieces are joined, and the words are
aligned ONCE across the joined result.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path
import os

_TOOLS_HOME = (Path(os.environ["ANAM_MEDIA_TOOLS_DIR"]) if os.environ.get("ANAM_MEDIA_TOOLS_DIR") else Path.home() / "anam-tools")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lyric_pipeline_probe import (  # noqa: E402
    WordTiming, _words_for_mms, find_beats, separate_stems, yield_to_the_house,
)

CHUNK_SECONDS = 30


def align_whole_song(vocal: Path, lyrics: str) -> list[WordTiming]:
    import soundfile as sf
    import torch
    import torchaudio

    bundle = torchaudio.pipelines.MMS_FA
    samples, sample_rate = sf.read(str(vocal), always_2d=True, dtype="float32")
    waveform = torch.from_numpy(samples).mean(dim=1).unsqueeze(0)
    if sample_rate != bundle.sample_rate:
        waveform = torchaudio.functional.resample(waveform, sample_rate, bundle.sample_rate)

    words = _words_for_mms(lyrics)
    if not words:
        raise ValueError("The lyrics hold no words the aligner can read (it reads a-z and apostrophes).")

    model = bundle.get_model(with_star=False).eval()
    step = CHUNK_SECONDS * bundle.sample_rate
    pieces = []
    with torch.inference_mode():
        for start in range(0, waveform.size(1), step):
            piece = waveform[:, start:start + step]
            if piece.size(1) < 400:        # under 25 ms: shorter than the model's first window
                continue
            emission, _ = model(piece)
            pieces.append(emission)
            print(f"[worker] heard {min(start + step, waveform.size(1)) / bundle.sample_rate:.0f}s", flush=True)
    emission = torch.cat(pieces, dim=1)

    spans_per_word = bundle.get_aligner()(emission[0], bundle.get_tokenizer()(words))
    seconds_per_frame = waveform.size(1) / emission.size(1) / bundle.sample_rate
    out = []
    for word, spans in zip(words, spans_per_word, strict=True):
        out.append(WordTiming(
            word=word,
            start=round(spans[0].start * seconds_per_frame, 3),
            end=round(spans[-1].end * seconds_per_frame, 3),
            score=round(sum(float(s.score) for s in spans) / len(spans), 4),
        ))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Beats and word timing for one whole song.")
    parser.add_argument("audio", type=Path)
    parser.add_argument("--lyrics", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--vocal", type=Path, default=None,
                        help="A vocal-only file (Suno's Lead Vocal stem). Skips separation.")
    parser.add_argument("--beat-checkpoint", default=str(_TOOLS_HOME / "models" / "beat-this" / "beat_this-final0.ckpt"))
    parser.add_argument("--model-dir", type=Path, default=_TOOLS_HOME / "models" / "audio-separator")
    args = parser.parse_args()
    yield_to_the_house()

    audio, out_dir = args.audio.resolve(), args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    took = {}

    t0 = time.monotonic()
    if args.vocal:
        vocal, stems, vocal_from = args.vocal.resolve(), [], "a stem that was already there"
    else:
        stems_dir = out_dir / "stems"
        stems_dir.mkdir(exist_ok=True)
        # separate_stems reuses the two wavs a first run left in stems/, so re-timing a song
        # with new words (studio_hands keeps stems/ and clears only the timing) is fast.
        reused = len(list(stems_dir.glob(f"{audio.stem}_*UVR-MDX-NET-Inst_HQ_3.wav"))) == 2
        stems = separate_stems(audio, stems_dir, args.model_dir.resolve())
        vocal = next((p for p in stems if "vocal" in p.name.lower()), None)
        if vocal is None:
            raise RuntimeError(f"The separator returned no vocal stem: {stems}")
        vocal_from = "separated earlier, reused" if reused else "separated here"
    took["stems_s"] = round(time.monotonic() - t0, 1)
    print(f"[worker] vocal: {vocal} ({vocal_from})", flush=True)

    t0 = time.monotonic()
    beats, downbeats = find_beats(audio, args.beat_checkpoint)
    took["beats_s"] = round(time.monotonic() - t0, 1)
    print(f"[worker] {len(beats)} beats, {len(downbeats)} downbeats", flush=True)

    t0 = time.monotonic()
    timings = align_whole_song(vocal, args.lyrics.read_text(encoding="utf-8"))
    took["align_s"] = round(time.monotonic() - t0, 1)

    report = {
        "source": str(audio),
        "lyrics": str(args.lyrics.resolve()),
        "vocal": str(vocal),
        "vocal_from": vocal_from,
        "stems": [str(Path(p).resolve()) for p in stems],
        "downbeats": downbeats,
        "beats": beats,
        "word_timings": [asdict(t) for t in timings],
        "took": took,
        "notes": {
            "alignment": "MMS_FA aligned the words we were given; it did not transcribe.",
            "device": "CPU",
            "chunk_seconds": CHUNK_SECONDS,
        },
    }
    (out_dir / "timing.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "words": len(timings), "took": took}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
