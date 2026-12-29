"""Self-check of the staged runtime. Run BY the staged interpreter (see build_runtime.py):

  <stage>/python/python.exe check_runtime.py <stage> <model_dir> <wav> [--gpu-first]

It opens no camera and no microphone, reads no stored key and writes nothing. The face model
runs on a blank image and the speech model on the synthetic test recording.
"""

from __future__ import annotations

import importlib.util
import sys
import time
import wave
from pathlib import Path


def main() -> int:
    stage, model_dir, wav = Path(sys.argv[1]).resolve(), Path(sys.argv[2]), Path(sys.argv[3])
    gpu_first = "--gpu-first" in sys.argv[4:]

    from refocus import config
    from refocus.stt import Transcriber

    with wave.open(str(wav), "rb") as w:
        duration = w.getnframes() / w.getframerate()

    if gpu_first:
        # What the worker does on a PC with an NVIDIA card but no CUDA run-time in the app.
        tr = Transcriber(model_dir / f"faster-whisper-{config.STT_MODEL}", prefer_gpu=True)
        t0 = time.perf_counter()
        segments = tr.transcribe(str(wav))
        print(f"  gpu-first: used={tr.device} audio={duration:.1f}s took={time.perf_counter() - t0:.1f}s segments={len(segments)}")
        return 0 if segments else 1

    # 1. Nothing is imported from outside the stage.
    if Path(sys.executable).resolve().parent != stage / "python":
        print(f"  not the staged interpreter: {sys.executable}")
        return 1
    outside = [p for p in sys.path if p and stage not in Path(p).resolve().parents and Path(p).resolve() != stage]
    if outside:
        print(f"  sys.path leaves the stage: {outside}")
        return 1
    if not sys.flags.ignore_environment:
        print("  interpreter still reads PYTHON* variables (python311._pth not applied)")
        return 1

    # 2. The simulation module is not shipped (FR-36).
    if importlib.util.find_spec("refocus.devtools") is not None:
        print("  refocus.devtools is present in the stage")
        return 1
    for banned in ("pytest", "pip", "nvidia"):
        if importlib.util.find_spec(banned) is not None:
            print(f"  {banned} is present in the stage")
            return 1

    # 3. Every module the server imports at start, plus the native libraries behind them.
    import av
    import ctranslate2
    import cv2
    import faster_whisper
    import fastapi
    import httpx
    import keyring
    import mediapipe
    import numpy
    import onnxruntime
    import sounddevice
    import soxr
    import uvicorn
    import websockets
    # Expression LCD (DEC-046). The backend survives without pyserial, so a stage that lost
    # it would look healthy and simply never find the display: fail here instead.
    import serial.tools.list_ports  # noqa: F401

    import refocus.activity, refocus.alerts, refocus.api, refocus.db, refocus.devices, refocus.keystore  # noqa: E401, F401
    import refocus.lcd, refocus.orchestrator, refocus.summary, refocus.worker  # noqa: E401, F401

    print(
        f"  python {sys.version.split()[0]} | fastapi {fastapi.__version__} uvicorn {uvicorn.__version__} websockets {websockets.__version__}"
        f" httpx {httpx.__version__} | mediapipe {mediapipe.__version__} opencv {cv2.__version__} numpy {numpy.__version__}"
    )
    print(
        f"  faster-whisper {faster_whisper.__version__} ctranslate2 {ctranslate2.__version__} av {av.__version__} onnxruntime {onnxruntime.__version__}"
        f" | sounddevice {sounddevice.__version__} ({sounddevice.get_portaudio_version()[1]}) soxr {soxr.__version__}"
    )
    print(f"  key store backend: {type(keyring.get_keyring()).__name__}")

    # 4. Face model: loads and runs. A blank image has no face.
    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision

    options = vision.FaceLandmarkerOptions(
        base_options=mp_python.BaseOptions(model_asset_path=str(model_dir / "face_landmarker.task")),
        running_mode=vision.RunningMode.IMAGE,
        num_faces=2,
        output_facial_transformation_matrixes=True,
    )
    with vision.FaceLandmarker.create_from_options(options) as landmarker:
        blank = numpy.full((config.CAMERA_HEIGHT, config.CAMERA_WIDTH, 3), 128, dtype=numpy.uint8)
        result = landmarker.detect(mediapipe.Image(image_format=mediapipe.ImageFormat.SRGB, data=blank))
    print(f"  face model: loaded, faces on a blank image = {len(result.face_landmarks)}")
    if result.face_landmarks:
        return 1

    # 5. Speech model on CPU int8 - the path every PC without the CUDA run-time takes.
    tr = Transcriber(model_dir / f"faster-whisper-{config.STT_MODEL}", prefer_gpu=False)
    t0 = time.perf_counter()
    segments = tr.transcribe(str(wav))
    took = time.perf_counter() - t0
    print(f"  speech model: used={tr.device} audio={duration:.1f}s took={took:.1f}s (model load included) segments={len(segments)}")
    return 0 if segments else 1


if __name__ == "__main__":
    sys.exit(main())
