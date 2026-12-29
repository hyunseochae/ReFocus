"""Backend entry point. Started by the Electron main process only.

  REFOCUS_TOKEN     per-launch secret (required)
  REFOCUS_DATA_DIR  user-profile data directory (required)
  REFOCUS_BUILD     'dev' enables FR-36 simulation routes; anything else is a release build
  REFOCUS_SECRET_STORE=memory  keep keys out of the OS credential store (isolated test runs)
  REFOCUS_LCD=off   do not look for the expression LCD on the serial ports (automated runs)

  REFOCUS_PARENT_PID  the Electron main process; the backend exits when it disappears

Prints one JSON line {"ready": true, "port": N} on stdout, then serves on 127.0.0.1:N.
Exits when asked via POST /shutdown or when the parent process dies, so no orphan process
keeps a camera or microphone open.

The parent is watched through its process handle, not through stdin: a thread blocked in a
synchronous read on an inherited stdin pipe makes every child process (the STT worker) hang
during start-up on Windows.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import socket
import sys
import threading
from pathlib import Path

from . import config
from .clock import RealClock
from .config import Paths


def _setup_logging(paths: Paths) -> None:
    handler = logging.handlers.RotatingFileHandler(paths.logs / "backend.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    # General logs must never carry keys, transcripts or request bodies (FR-32).
    for noisy in ("httpx", "httpcore", "faster_whisper", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _watch_parent(pid: int, on_exit) -> None:
    """Block until the parent process exits, then ask the server to stop."""
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        SYNCHRONIZE, INFINITE = 0x00100000, 0xFFFFFFFF
        handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if handle:
            kernel32.WaitForSingleObject(handle, INFINITE)
            kernel32.CloseHandle(handle)
    else:  # pragma: no cover - the product targets Windows
        import time

        while os.getppid() == pid:
            time.sleep(1.0)
    on_exit()


def main() -> int:
    token = os.environ.get("REFOCUS_TOKEN")
    data_dir = os.environ.get("REFOCUS_DATA_DIR")
    if not token or len(token) < 32 or not data_dir:
        print(json.dumps({"ready": False, "error": "missing_environment"}), flush=True)
        return 2

    build = config.build_mode()
    paths = Paths(Path(data_dir), config.default_model_dir())
    paths.ensure()
    _setup_logging(paths)
    log = logging.getLogger("refocus.server")

    import uvicorn

    from .activity import system_idle_ms
    from .alerts import PushClient
    from .api import create_app
    from .db import Database
    from .devices import DeviceToolkit, OpenCvCamera, SoundDeviceMic
    from .keystore import KeyringStore, MemoryStore
    from .lcd import LcdLink, NullLcd
    from .orchestrator import Orchestrator
    from .worker import ProcessExecutor

    clock = RealClock()
    db = Database(paths.db)
    if os.environ.get("REFOCUS_SECRET_STORE") == "memory":
        secrets = MemoryStore()
    else:
        secrets = KeyringStore("ReFocus-dev" if build == "dev" else "ReFocus")
    push = PushClient(lambda: (secrets.get("pushover_user_key"), secrets.get("pushover_app_token")))
    orch = Orchestrator(
        db=db,
        clock=clock,
        paths=paths,
        secrets=secrets,
        camera=OpenCvCamera(paths.face_model, clock),
        mic=SoundDeviceMic(clock),
        push=push,
        executor=ProcessExecutor(paths.stt_model),
        toolkit=DeviceToolkit(paths.face_model),
        build=build,
        activity=system_idle_ms,
        # Optional hardware (DEC-046). Absent or busy, it changes nothing else.
        lcd=NullLcd() if os.environ.get("REFOCUS_LCD") == "off" else LcdLink(),
    )

    server_box: dict = {}

    def request_shutdown() -> None:
        server = server_box.get("server")
        if server is not None:
            server.should_exit = True

    app = create_app(orch, token, on_shutdown=request_shutdown)
    if build == "dev":
        from . import devtools  # never imported in a release build (T-36)

        fixture = Path(__file__).resolve().parent.parent / "fixtures" / "lecture_ko.wav"
        tools = devtools.DevTools(orch, clock, fixture, os.environ.get("REFOCUS_DEV_STT", "auto"))
        devtools.install(app, tools)

    orch.startup()
    orch.start_loop()

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", int(os.environ.get("REFOCUS_PORT", "0"))))
    port = sock.getsockname()[1]

    parent_pid = os.environ.get("REFOCUS_PARENT_PID")
    if parent_pid and parent_pid.isdigit():
        threading.Thread(
            target=_watch_parent, args=(int(parent_pid), request_shutdown), name="refocus-parent-watch", daemon=True
        ).start()

    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, ws="websockets-sansio"))
    server_box["server"] = server
    print(json.dumps({"ready": True, "port": port, "build": build}), flush=True)
    log.info("backend ready build=%s", build)
    try:
        server.run(sockets=[sock])
    finally:
        orch.shutdown()
        db.close()
        log.info("backend stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
