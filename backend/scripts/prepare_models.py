"""Download the local models before going offline (SPEC 9: 패키지·모델을 오프라인 시작 전에 준비).

  python scripts/prepare_models.py            # face landmarker + Faster-Whisper small
  python scripts/prepare_models.py --face     # face landmarker only

Nothing is downloaded at run time: the app only reads backend/models/.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from refocus import config  # noqa: E402

FACE_URL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def prepare_face(model_dir: Path) -> None:
    target = model_dir / "face_landmarker.task"
    if not target.is_file():
        print("downloading face_landmarker.task …")
        tmp = target.with_suffix(".tmp")
        urllib.request.urlretrieve(FACE_URL, tmp)
        tmp.replace(target)
    print(f"face_landmarker.task  {target.stat().st_size:>12,d} B  sha256={sha256(target)}")


def prepare_stt(model_dir: Path) -> None:
    from faster_whisper import download_model

    target = model_dir / f"faster-whisper-{config.STT_MODEL}"
    if not (target / "model.bin").is_file():
        print(f"downloading Faster-Whisper {config.STT_MODEL} …")
        download_model(config.STT_MODEL, output_dir=str(target))
    for name in ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt"):
        f = target / name
        if f.is_file():
            print(f"{target.name}/{name:<16} {f.stat().st_size:>12,d} B  sha256={sha256(f)}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--face", action="store_true", help="face landmarker only")
    parser.add_argument("--stt", action="store_true", help="speech model only")
    args = parser.parse_args()
    model_dir = config.default_model_dir()
    model_dir.mkdir(parents=True, exist_ok=True)
    if args.face or not args.stt:
        prepare_face(model_dir)
    if args.stt or not args.face:
        prepare_stt(model_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
