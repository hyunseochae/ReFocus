"""Local transcription with Faster-Whisper (FR-26). The audio never leaves the PC.

The model must already be on disk (prepared before going offline) — it is never downloaded
at job time. GPU (CUDA 12 / cuDNN 9) is tried first; on any GPU failure the job falls back
to CPU int8 once.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from . import config

log = logging.getLogger("refocus.stt")


class ModelMissing(RuntimeError):
    pass


def model_ready(model_dir: Path) -> bool:
    return (model_dir / "model.bin").is_file() and (model_dir / "config.json").is_file()


def add_cuda_dll_dirs() -> list[str]:
    """Make the pip-installed CUDA runtime DLLs loadable on Windows."""
    added: list[str] = []
    if sys.platform != "win32":
        return added
    for base in map(Path, sys.path):
        nvidia = base / "nvidia"
        if not nvidia.is_dir():
            continue
        for bin_dir in nvidia.glob("*/bin"):
            try:
                os.add_dll_directory(str(bin_dir))
            except OSError:
                continue
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
            added.append(str(bin_dir))
    return added


class Transcriber:
    def __init__(self, model_dir: Path, prefer_gpu: bool = True, cpu_threads: int | None = None) -> None:
        self.model_dir = model_dir
        self.prefer_gpu = prefer_gpu
        self.cpu_threads = cpu_threads or max(1, (os.cpu_count() or 4) // 2)
        self._model = None
        self.device = "none"

    def _load(self, device: str):
        from faster_whisper import WhisperModel

        if not model_ready(self.model_dir):
            raise ModelMissing(str(self.model_dir.name))
        if device == "cuda":
            add_cuda_dll_dirs()
            model = WhisperModel(str(self.model_dir), device="cuda", compute_type="float16", local_files_only=True)
        else:
            model = WhisperModel(
                str(self.model_dir),
                device="cpu",
                compute_type="int8",
                cpu_threads=self.cpu_threads,
                local_files_only=True,
            )
        self._model = model
        self.device = device
        return model

    def _run(self, wav_path: str) -> list[dict]:
        assert self._model is not None
        segments, _info = self._model.transcribe(
            wav_path,
            language=config.STT_LANGUAGE,
            beam_size=5,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        out: list[dict] = []
        for seg in segments:
            text = (seg.text or "").strip()
            if not text:
                continue
            out.append(
                {
                    "t0": int(round(seg.start * 1000)),
                    "t1": int(round(seg.end * 1000)),
                    "text": text,
                    # avg_logprob < -1 is an "uncertain" candidate (FR-26).
                    "flag": "uncertain" if seg.avg_logprob < config.UNCERTAIN_LOGPROB else "ok",
                }
            )
        out.sort(key=lambda s: (s["t0"], s["t1"]))
        return out

    def transcribe(self, wav_path: str) -> list[dict]:
        """Returns time-ordered segments; an empty list means "no speech"."""
        if self._model is None:
            if self.prefer_gpu:
                try:
                    self._load("cuda")
                except ModelMissing:
                    raise
                except Exception as exc:  # missing DLL, unsupported GPU, out of memory …
                    log.warning("GPU load failed (%s); using CPU int8", type(exc).__name__)
                    self._load("cpu")
            else:
                self._load("cpu")
        try:
            return self._run(wav_path)
        except Exception as exc:
            if self.device != "cuda":
                raise
            log.warning("GPU transcription failed (%s); retrying once on CPU int8", type(exc).__name__)
            self._load("cpu")
            return self._run(wav_path)
