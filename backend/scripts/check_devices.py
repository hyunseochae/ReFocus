"""Environment check (I0 / P2): open the real webcam and microphone together for a few
seconds through the same classes the app uses. Prints counts only — no frame or sample
is stored anywhere.

  python scripts/check_devices.py [seconds]
"""
from __future__ import annotations

import queue
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from refocus import config  # noqa: E402
from refocus.clock import RealClock  # noqa: E402
from refocus.devices import DeviceToolkit, OpenCvCamera, SoundDeviceMic  # noqa: E402
from refocus.sources import DeviceError  # noqa: E402


def main() -> int:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 6.0
    clock = RealClock()
    model = config.default_model_dir() / "face_landmarker.task"
    listing = DeviceToolkit(model).list_devices()
    print("cameras:", [c["name"] for c in listing["cameras"]])
    print("mics   :", [m["name"] for m in listing["mics"]])
    inbox: "queue.SimpleQueue[tuple]" = queue.SimpleQueue()
    cam, mic = OpenCvCamera(model, clock), SoundDeviceMic(clock)
    t_open = time.perf_counter()
    try:
        cam.open(None, inbox.put, 1)
    except DeviceError as exc:
        print("camera open failed:", exc.code)
        return 1
    print(f"camera opened in {time.perf_counter() - t_open:.1f}s: {cam.name}")
    try:
        mic.open(None, inbox.put, 1)
        print(f"mic opened: {mic.name} (stream rate {mic._native_rate} Hz -> 16000 Hz mono PCM16)")
    except DeviceError as exc:
        print("mic open failed:", exc.code)
    frames = valid = samples = gaps = 0
    reasons: dict[str, int] = {}
    stamps: list[int] = []
    ears: list[float] = []
    pitches: list[float] = []
    peak = 0
    first_ms = None
    start = clock.now_ms()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            msg = inbox.get(timeout=0.1)
        except queue.Empty:
            continue
        kind = msg[0]
        if kind == "frame":
            frames += 1
            stamps.append(msg[2].t_ms)
            if msg[2].valid:
                valid += 1
                ears.append(msg[2].ear)
                pitches.append(msg[2].pitch_deg)
            else:
                reasons[msg[2].invalid_reason] = reasons.get(msg[2].invalid_reason, 0) + 1
        elif kind == "audio":
            samples += int(msg[2].size)
            peak = max(peak, int(abs(msg[2].astype("int32")).max()))
        elif kind == "audio_start":
            first_ms = msg[2]
        elif kind == "audio_gap":
            gaps += 1
        elif kind in ("cam_error", "mic_lost"):
            print("device event:", kind, msg[2:] )
    end_ms = clock.now_ms()
    elapsed = (end_ms - start) / 1000
    t_close = time.perf_counter()
    cam.close()
    mic.close()
    print(f"closed in {time.perf_counter() - t_close:.1f}s")
    intervals = sorted(b - a for a, b in zip(stamps, stamps[1:]))
    p95 = intervals[int(len(intervals) * 0.95)] if intervals else None
    print(f"frames={frames} ({frames / elapsed:.1f} fps) valid={valid} invalid={reasons} interval_p95={p95} ms max={intervals[-1] if intervals else None} ms")
    if ears:
        print(f"ear median={sorted(ears)[len(ears) // 2]:.3f} pitch_down median={sorted(pitches)[len(pitches) // 2]:.1f} deg")
    if first_ms is not None:
        expected = (end_ms - first_ms) * 16
        import math
        print(f"audio samples={samples} ({samples / 16000:.2f}s) expected~{expected} gaps={gaps} peak={20 * math.log10(max(peak, 1) / 32768):.1f} dBFS")
    print("released: camera", not cam.is_open, "mic", not mic.is_open)
    return 0


if __name__ == "__main__":
    sys.exit(main())
