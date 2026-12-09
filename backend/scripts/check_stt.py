"""Environment check (I0 / P4): transcribe the Korean test recording on GPU and on CPU int8."""
from __future__ import annotations

import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from refocus import config  # noqa: E402
from refocus.stt import Transcriber  # noqa: E402


def main() -> int:
    wav = ROOT / "fixtures" / "lecture_ko.wav"
    with wave.open(str(wav), "rb") as w:
        duration = w.getnframes() / w.getframerate()
    model_dir = config.default_model_dir() / f"faster-whisper-{config.STT_MODEL}"
    for prefer_gpu in (True, False):
        tr = Transcriber(model_dir, prefer_gpu=prefer_gpu)
        t0 = time.perf_counter()
        segments = tr.transcribe(str(wav))
        first = time.perf_counter() - t0
        t0 = time.perf_counter()
        segments = tr.transcribe(str(wav))
        warm = time.perf_counter() - t0
        uncertain = sum(1 for s in segments if s["flag"] == "uncertain")
        print(f"requested={'gpu' if prefer_gpu else 'cpu'} used={tr.device} audio={duration:.1f}s "
              f"first={first:.1f}s warm={warm:.1f}s rtf={warm / duration:.3f} segments={len(segments)} uncertain={uncertain}")
        if prefer_gpu:
            for s in segments[:3]:
                print(f"  [{s['t0']:>6}-{s['t1']:>6}] {s['flag']:<9} {s['text']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
