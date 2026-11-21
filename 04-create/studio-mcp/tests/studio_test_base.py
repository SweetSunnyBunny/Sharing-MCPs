"""Shared test pieces: a throwaway STUDIO_HOME per test, and synthetic audio made on the spot.

No test uses a real song, a real picture of anyone, a network or a model download.
"""

from __future__ import annotations

import math
import os
import shutil
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
if str(PACKAGE) not in sys.path:
    sys.path.insert(0, str(PACKAGE))

from studio import config  # noqa: E402

_KEYS = [v for v in config.ENV_NAMES.values()] + ["STUDIO_HOME", "STUDIO_CONFIG"]


class TempHome(unittest.TestCase):
    """Every test gets its own empty STUDIO_HOME, and the settings are read fresh."""

    def setUp(self):
        super().setUp()
        self._saved_env = {k: os.environ.get(k) for k in _KEYS}
        for k in _KEYS:
            os.environ.pop(k, None)
        self.home = Path(tempfile.mkdtemp(prefix="studio-test-"))
        os.environ["STUDIO_HOME"] = str(self.home)
        self.settings = config.ensure_home(config.load(refresh=True))

    def tearDown(self):
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        config.load(refresh=True)
        shutil.rmtree(self.home, ignore_errors=True)
        super().tearDown()

    def write_config(self, **settings) -> None:
        import json
        (self.home / "studio.config.json").write_text(json.dumps(settings), encoding="utf-8")
        self.settings = config.ensure_home(config.load(refresh=True))


def tone_wav(path: Path, seconds: float = 4.0, rate: int = 16000, bpm: float = 120.0,
             voiced: list[tuple[float, float]] | None = None) -> Path:
    """A mono 16-bit wav: a soft click on every beat, plus a steady 220 Hz "voice" inside the
    given (start, end) spans. Enough for beat, envelope and voice checks; it sings no words."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(seconds * rate)
    beat = 60.0 / bpm
    voiced = voiced or []
    frames = bytearray()
    for i in range(n):
        t = i / rate
        x = 0.0
        since = t % beat
        if since < 0.03:
            x += 0.5 * math.exp(-since * 120) * math.sin(2 * math.pi * 1000 * t)
        if any(a <= t < b for a, b in voiced):
            x += 0.4 * math.sin(2 * math.pi * 220 * t)
        frames += struct.pack("<h", max(-32767, min(32767, int(x * 32767))))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return path
