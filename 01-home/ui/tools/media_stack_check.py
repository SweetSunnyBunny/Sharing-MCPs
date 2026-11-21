"""Verify the isolated media-prep environment without downloading models."""

from __future__ import annotations

import json
import sys
from importlib import import_module, metadata


EXPECTED = {
    "torch": "2.11.0",
    "torchaudio": "2.11.0",
    "torchvision": "0.26.0",
    "audio-separator": "0.47.1",
    "beat-this": "1.1.0",
    "spandrel": "0.4.2",
}


def main() -> int:
    versions = {name: metadata.version(name) for name in EXPECTED}
    mismatches = {
        name: {"expected": expected, "actual": versions[name]}
        for name, expected in EXPECTED.items()
        if versions[name] != expected
    }

    torch = import_module("torch")
    torchaudio = import_module("torchaudio")
    import_module("torchvision")
    import_module("spandrel")
    import_module("audio_separator.separator")
    import_module("beat_this.inference")

    report = {
        "ok": not mismatches and hasattr(torchaudio.pipelines, "MMS_FA"),
        "python": sys.version.split()[0],
        "versions": versions,
        "mismatches": mismatches,
        "cuda_available": torch.cuda.is_available(),
        "cuda_version": torch.version.cuda,
        "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
        "known_lyrics_aligner": "torchaudio.pipelines.MMS_FA"
        if hasattr(torchaudio.pipelines, "MMS_FA")
        else None,
        "note": "Tested on CPU; models download only the first time they are used.",
    }
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
