"""Exercise the isolated lyric-video prep stack on one short audio clip.

This is deliberately a probe rather than a renderer. It proves the three
inputs a future Remotion composition needs: vocal/instrumental stems, beats
and downbeats, and word timing for lyrics the author already supplied.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
import os

_TOOLS_HOME = (Path(os.environ["ANAM_MEDIA_TOOLS_DIR"]) if os.environ.get("ANAM_MEDIA_TOOLS_DIR") else Path.home() / "anam-tools")


@dataclass(frozen=True)
class WordTiming:
    word: str
    start: float
    end: float
    score: float


def yield_to_the_house() -> None:
    """Run below normal priority so a long CPU separation never starves the house.

    At normal priority a full chorus slows chat and everything else on the
    machine until it finishes.
    Windows children (the separator's workers, ffmpeg) inherit this class.
    """
    import os
    import sys

    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
            kernel32 = ctypes.windll.kernel32
            # 64-bit: the pseudo-handle must stay a HANDLE, or ctypes truncates it to int.
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)
        else:
            os.nice(10)
    except Exception:
        pass  # being polite is best-effort; never fail the probe over it


def _round_times(values) -> list[float]:
    return [round(float(value), 3) for value in values]


def separate_stems(audio: Path, output_dir: Path, model_dir: Path) -> list[Path]:
    from audio_separator.separator import Separator

    cached = sorted(output_dir.glob(f"{audio.stem}_*UVR-MDX-NET-Inst_HQ_3.wav"))
    if len(cached) == 2:
        return cached

    separator = Separator(
        log_level=20,
        model_file_dir=str(model_dir),
        output_dir=str(output_dir),
        output_format="WAV",
        mdx_params={
            "hop_length": 1024,
            "segment_size": 256,
            "overlap": 0.25,
            "batch_size": 1,
            "enable_denoise": False,
        },
    )
    separator.load_model("UVR-MDX-NET-Inst_HQ_3.onnx")
    return [output_dir / name for name in separator.separate(str(audio))]


def find_beats(audio: Path, checkpoint: str) -> tuple[list[float], list[float]]:
    from beat_this.inference import File2Beats

    beats, downbeats = File2Beats(
        checkpoint_path=checkpoint,
        device="cpu",
        float16=False,
        dbn=False,
    )(str(audio))
    return _round_times(beats), _round_times(downbeats)


def _words_for_mms(lyrics: str) -> list[str]:
    # MMS_FA's English tokenizer accepts lowercase a-z plus apostrophes.
    cleaned = re.sub(r"[^a-z'\s-]", " ", lyrics.lower()).replace("-", " ")
    return [word.strip("'") for word in cleaned.split() if word.strip("'")]


def align_known_lyrics(audio: Path, lyrics: str) -> list[WordTiming]:
    import soundfile as sf
    import torch
    import torchaudio

    bundle = torchaudio.pipelines.MMS_FA
    samples, sample_rate = sf.read(str(audio), always_2d=True, dtype="float32")
    waveform = torch.from_numpy(samples).mean(dim=1).unsqueeze(0)
    if sample_rate != bundle.sample_rate:
        waveform = torchaudio.functional.resample(
            waveform, sample_rate, bundle.sample_rate
        )

    words = _words_for_mms(lyrics)
    if not words:
        raise ValueError("Lyrics contain no words supported by the MMS_FA tokenizer")

    model = bundle.get_model(with_star=False).eval()
    tokenizer = bundle.get_tokenizer()
    aligner = bundle.get_aligner()
    with torch.inference_mode():
        emission, _ = model(waveform)

    token_spans = aligner(emission[0], tokenizer(words))
    seconds_per_frame = (
        waveform.size(1) / emission.size(1) / bundle.sample_rate
    )
    timings = []
    for word, spans in zip(words, token_spans, strict=True):
        score = sum(float(span.score) for span in spans) / len(spans)
        timings.append(
            WordTiming(
                word=word,
                start=round(spans[0].start * seconds_per_frame, 3),
                end=round(spans[-1].end * seconds_per_frame, 3),
                score=round(score, 4),
            )
        )
    return timings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Probe stems, beats, and known-lyric alignment for one clip."
    )
    parser.add_argument("audio", type=Path)
    parser.add_argument("--lyrics", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--beat-checkpoint",
        default=str(_TOOLS_HOME / "models" / "beat-this" / "beat_this-final0.ckpt"),
        help="Beat This! checkpoint name, URL, or local .ckpt path.",
    )
    parser.add_argument(
        "--model-dir",
        type=Path,
        default=_TOOLS_HOME / "models" / "audio-separator",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    yield_to_the_house()
    audio = args.audio.resolve()
    lyrics_path = args.lyrics.resolve()
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    args.model_dir.mkdir(parents=True, exist_ok=True)

    stems = separate_stems(audio, output_dir, args.model_dir.resolve())
    vocal = next((path for path in stems if "vocal" in path.name.lower()), None)
    if vocal is None:
        raise RuntimeError(f"Separator returned no vocal stem: {stems}")

    beats, downbeats = find_beats(audio, args.beat_checkpoint)
    timings = align_known_lyrics(vocal, lyrics_path.read_text(encoding="utf-8"))
    report = {
        "source": str(audio),
        "lyrics": str(lyrics_path),
        "stems": [str(path.resolve()) for path in stems],
        "downbeats": downbeats,
        "beats": beats,
        "word_timings": [asdict(timing) for timing in timings],
        "notes": {
            "alignment": "MMS_FA aligned author-supplied words; it did not transcribe.",
            "device": "CPU baseline",
        },
    }
    report_path = output_dir / "lyric-pipeline-report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "report": str(report_path), **report}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
