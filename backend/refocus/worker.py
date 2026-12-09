"""Recovery worker — runs STT and the summary request in a process separate from capture
(FR-25). Concurrency is 1: the process handles one request at a time.

The worker never writes to the database. It returns results to the backend, which is the
only writer and decides whether a result may still be committed (e.g. not after a delete).
"""

from __future__ import annotations

import logging
import multiprocessing as mp
import os
import sys
import wave
from pathlib import Path
from typing import Any

log = logging.getLogger("refocus.worker")

_STUB_SCRIPT = [
    "오늘은 운영체제의 프로세스 스케줄링을 이어서 보겠습니다.",
    "먼저 선점형 스케줄링과 비선점형 스케줄링의 차이를 정리하겠습니다.",
    "선점형은 실행 중인 프로세스를 운영체제가 중단시킬 수 있습니다.",
    "라운드 로빈은 각 프로세스에 같은 길이의 시간 할당량을 줍니다.",
    "시간 할당량이 너무 짧으면 문맥 교환 비용이 커집니다.",
    "예를 들어 할당량이 십 밀리초이고 프로세스가 세 개라면 삼십 밀리초마다 한 바퀴를 돕니다.",
    "다음으로 우선순위 스케줄링에서 생기는 기아 문제를 보겠습니다.",
    "에이징은 오래 기다린 프로세스의 우선순위를 조금씩 올리는 방법입니다.",
]


def stub_transcribe(wav_path: str) -> list[dict]:
    """Dev-build stand-in (FR-36): scripted segments laid over the real clip length."""
    with wave.open(wav_path, "rb") as w:
        duration_ms = int(w.getnframes() * 1000 / w.getframerate())
    if duration_ms < 1500:
        return []
    step = max(3000, duration_ms // len(_STUB_SCRIPT))
    out: list[dict] = []
    t = 0
    for i, line in enumerate(_STUB_SCRIPT):
        if t + 1000 > duration_ms:
            break
        t1 = min(duration_ms, t + step - 300)
        out.append({"t0": t, "t1": t1, "text": line, "flag": "uncertain" if i == 4 else "ok"})
        t += step
    return out


def _lower_priority() -> None:
    """Real-time capture comes first: the worker runs below normal priority."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        ctypes.windll.kernel32.SetPriorityClass(handle, BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:
        pass


def worker_main(conn: Any, model_dir: str) -> None:
    from . import stt as stt_mod
    from . import summary as summary_mod

    _lower_priority()
    transcriber = None
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            break
        op = msg.get("op")
        if op == "shutdown":
            break
        jid = msg.get("jid")
        try:
            if op == "transcribe":
                if msg.get("stub_stt"):
                    segments = stub_transcribe(msg["wav"])
                    device = "stub"
                else:
                    if transcriber is None:
                        transcriber = stt_mod.Transcriber(Path(model_dir), prefer_gpu=not msg.get("force_cpu"))
                    segments = transcriber.transcribe(msg["wav"])
                    device = transcriber.device
                conn.send({"jid": jid, "op": op, "ok": True, "segments": segments, "device": device})
            elif op == "summarize":
                if msg.get("stub_api"):
                    outcome = summary_mod.stub_summary(msg["model"], msg["segments"])
                else:
                    outcome = summary_mod.call_openai(msg["api_key"], msg["model"], msg["segments"])
                conn.send({"jid": jid, "op": op, "ok": True, "outcome": outcome.to_dict()})
            else:
                conn.send({"jid": jid, "op": op, "ok": False, "error": "bad_request"})
        except stt_mod.ModelMissing:
            conn.send({"jid": jid, "op": op, "ok": False, "error": "stt_model_missing"})
        except Exception as exc:  # never include transcript text or keys in the message
            conn.send({"jid": jid, "op": op, "ok": False, "error": "failed", "detail": type(exc).__name__})


class ProcessExecutor:
    """Owns the single worker process. Started lazily, stopped after a long idle period."""

    IDLE_STOP_MS = 5 * 60_000

    def __init__(self, model_dir: Path) -> None:
        self._model_dir = model_dir
        self._ctx = mp.get_context("spawn")
        self._proc: Any = None
        self._conn: Any = None
        self._current: dict | None = None

    @property
    def busy(self) -> bool:
        return self._current is not None

    def _ensure(self) -> None:
        if self._proc is not None and self._proc.is_alive():
            return
        parent, child = self._ctx.Pipe()
        proc = self._ctx.Process(target=worker_main, args=(child, str(self._model_dir)), name="refocus-worker", daemon=True)
        proc.start()
        child.close()
        self._proc, self._conn = proc, parent

    def submit(self, request: dict) -> None:
        if self._current is not None:
            raise RuntimeError("worker concurrency is 1")
        self._ensure()
        self._current = request
        self._conn.send(request)

    def poll(self) -> list[dict]:
        results: list[dict] = []
        if self._conn is None:
            return results
        try:
            while self._conn.poll():
                results.append(self._conn.recv())
                self._current = None
        except (EOFError, OSError):
            pass
        if self._current is not None and self._proc is not None and not self._proc.is_alive():
            req, self._current = self._current, None
            results.append({"jid": req.get("jid"), "op": req.get("op"), "ok": False, "error": "worker_died"})
            self._proc, self._conn = None, None
        return results

    def stop_if_idle(self) -> None:
        if self._current is None:
            self.shutdown()

    def shutdown(self, timeout_s: float = 5.0) -> None:
        proc, conn = self._proc, self._conn
        self._proc, self._conn, self._current = None, None, None
        if proc is None:
            return
        try:
            if conn is not None:
                conn.send({"op": "shutdown"})
        except (OSError, ValueError):
            pass
        proc.join(timeout_s)
        if proc.is_alive():
            proc.terminate()
            proc.join(2.0)
        if conn is not None:
            conn.close()

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None and self._proc.is_alive() else None


class InlineExecutor:
    """Runs requests in-process with injected functions — unit/integration tests."""

    def __init__(self, transcribe=None, summarize=None) -> None:
        self.transcribe = transcribe or (lambda req: {"ok": True, "segments": []})
        self.summarize = summarize or (lambda req: {"ok": False, "error": "failed"})
        self._results: list[dict] = []
        self.calls: list[dict] = []
        self.hold = False  # True = keep the request "running" until release()
        self._held: dict | None = None

    @property
    def busy(self) -> bool:
        return self._held is not None

    def submit(self, request: dict) -> None:
        if self._held is not None:
            raise RuntimeError("worker concurrency is 1")
        self.calls.append(request)
        if self.hold:
            self._held = request
        else:
            self._results.append(self._execute(request))

    def _execute(self, request: dict) -> dict:
        fn = self.transcribe if request["op"] == "transcribe" else self.summarize
        result = dict(fn(request))
        result.setdefault("jid", request["jid"])
        result.setdefault("op", request["op"])
        return result

    def release(self) -> None:
        if self._held is not None:
            req, self._held = self._held, None
            self._results.append(self._execute(req))

    def poll(self) -> list[dict]:
        out, self._results = self._results, []
        return out

    def stop_if_idle(self) -> None:
        pass

    def shutdown(self, timeout_s: float = 0) -> None:
        self._held = None


if __name__ == "__main__":  # pragma: no cover - manual check
    print(os.getpid())
