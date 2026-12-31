"""Local API (SPEC 9.2 로컬 API 계약). Bound to 127.0.0.1 on a random port.

Every request — including the WebSocket — must carry the per-launch secret that only the
Electron main process knows. The renderer never talks to this API directly.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import re
from contextlib import asynccontextmanager
from typing import Any, Callable

from fastapi import Body, FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response, StreamingResponse

from . import config, views
from .errors import ApiError
from .orchestrator import Orchestrator

log = logging.getLogger("refocus.api")
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
_BLOCK = 256 * 1024


def file_blocks(path, lo: int, hi: int):
    """The bytes lo..hi of a recording, a block at a time.

    The file is opened for each block and closed again before the block is handed over. A
    listener that stops reading in the middle (a paused player, a request dropped after a seek)
    therefore holds no handle, and deleting the recording is not put off because of it (FR-31):
    on Windows an open file cannot be removed. A file that is gone ends the stream."""
    pos = lo
    while pos <= hi:
        try:
            with open(path, "rb") as f:
                f.seek(pos)
                block = f.read(min(_BLOCK, hi - pos + 1))
        except OSError:
            return
        if not block:
            return
        pos += len(block)
        yield block


def create_app(orch: Orchestrator, token: str, on_shutdown: Callable[[], None] | None = None) -> FastAPI:
    subscribers: set[asyncio.Queue] = set()
    state: dict[str, Any] = {"loop": None}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        state["loop"] = asyncio.get_running_loop()
        yield
        state["loop"] = None

    app = FastAPI(title="ReFocus local API", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    def authorized(value: str | None) -> bool:
        return bool(value) and hmac.compare_digest(value.encode(), token.encode())

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if not authorized(request.headers.get(config.AUTH_HEADER)):
            return JSONResponse({"code": "unauthorized"}, status_code=401)
        return await call_next(request)

    @app.exception_handler(ApiError)
    async def api_error(_request: Request, exc: ApiError):
        return JSONResponse({"code": exc.code, "message": exc.message}, status_code=exc.status)

    # ------------------------------------------------------------------ fan-out
    def fanout(kind: str, payload: dict) -> None:
        for q in list(subscribers):
            if kind == "preview" and q.qsize() > 20:
                continue  # previews are disposable
            try:
                q.put_nowait((kind, payload))
            except asyncio.QueueFull:
                subscribers.discard(q)  # the client re-reads GET /state on reconnect

    def listener(kind: str, payload: dict) -> None:
        loop = state["loop"]
        if loop is not None and subscribers:
            loop.call_soon_threadsafe(fanout, kind, payload)

    orch.add_listener(listener)

    @app.websocket("/events")
    async def events(ws: WebSocket) -> None:
        if not authorized(ws.headers.get(config.AUTH_HEADER)):
            await ws.close(code=4401)
            return
        await ws.accept()
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        subscribers.add(q)
        try:
            await ws.send_json({"type": "snapshot", "snapshot": await asyncio.to_thread(orch.snapshot)})
            while True:
                kind, payload = await q.get()
                if q not in subscribers:
                    break
                if kind == "snapshot":
                    await ws.send_json({"type": "snapshot", "snapshot": payload})
                else:
                    await ws.send_json({"type": "preview", "frame": payload})
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            subscribers.discard(q)

    # ------------------------------------------------------------------ state
    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "build": orch.build}

    @app.get("/state")
    def get_state() -> dict:
        return orch.snapshot()

    @app.post("/onboarding/complete")
    def onboarding_complete() -> dict:
        return orch.complete_onboarding()

    # ------------------------------------------------------------------ sessions
    @app.post("/sessions")
    def start_session(body: dict = Body(...)) -> dict:
        return orch.start_session(body.get("recording"), body.get("external_summary", False))

    @app.post("/sessions/{sid}/actions")
    def session_action(sid: str, body: dict = Body(...)) -> dict:
        return orch.session_action(None if sid == "current" else sid, body.get("action"))

    @app.post("/sessions/current/consent")
    def consent(body: dict = Body(...)) -> dict:
        return orch.update_consent(body.get("recording"), body.get("external_summary"))

    @app.post("/events/{eid}/ack")
    def ack(eid: str, body: dict = Body(...)) -> dict:
        return orch.ack(eid, body.get("reason"), str(body.get("command_id") or ""))

    @app.post("/power/suspend")
    def power_suspend() -> dict:
        return orch.power_suspend()

    # ------------------------------------------------------------------ calibration / devices
    @app.post("/calibration/{action}")
    def calibration(action: str) -> dict:
        if action == "prepare":
            return orch.calibration_prepare()
        if action == "start":
            return orch.calibration_start()
        if action == "cancel":
            return orch.calibration_cancel()
        raise ApiError(404, "not_found")

    @app.post("/check/{action}")
    def check(action: str) -> dict:
        if action == "start":
            return orch.check_start()
        if action == "stop":
            return orch.check_stop()
        raise ApiError(404, "not_found")

    @app.get("/devices")
    def devices() -> dict:
        return orch.toolkit.list_devices()

    @app.post("/devices/probe/{kind}")
    def probe(kind: str, body: dict = Body(default={})) -> dict:
        device_id = body.get("id")
        if kind == "camera":
            with orch.lock:
                in_use = orch.camera.is_open
                name = orch.camera.name
            if in_use:
                # Never fight the running capture for the device.
                return {"ok": True, "name": name, "opened": True, "first_frame": True,
                        "width": config.CAMERA_WIDTH, "height": config.CAMERA_HEIGHT, "fps": None, "error": None}
            return orch.toolkit.probe_camera(device_id)
        if kind == "mic":
            with orch.lock:
                in_use = orch.mic.is_open
                name = orch.mic.name
            if in_use:
                return {"ok": True, "name": name, "native_rate": None, "peak_dbfs": None, "error": None}
            return orch.toolkit.probe_mic(device_id)
        raise ApiError(404, "not_found")

    # ------------------------------------------------------------------ mobile
    @app.post("/mobile/test")
    def mobile_test() -> dict:
        return orch.mobile_test()

    @app.post("/mobile/observations")
    def mobile_observe(body: dict = Body(...)) -> dict:
        return orch.mobile_observe(body)

    # ------------------------------------------------------------------ settings / secrets
    @app.get("/settings")
    def get_settings() -> dict:
        return orch.get_settings()

    @app.patch("/settings")
    def patch_settings(body: dict = Body(...)) -> dict:
        return orch.update_settings(body)

    @app.get("/secrets")
    def get_secrets() -> dict:
        return orch.secrets_view()

    @app.put("/secrets/{name}")
    def put_secret(name: str, body: dict = Body(...)) -> dict:
        value = body.get("value")
        if not isinstance(value, str):
            raise ApiError(422, "bad_request")
        return orch.set_secret(name, value)

    @app.delete("/secrets/{name}")
    def delete_secret(name: str) -> dict:
        return orch.set_secret(name, None)

    # ------------------------------------------------------------------ notes / audio
    @app.get("/notes")
    def notes() -> list:
        with orch.lock:
            return views.notes_list(orch.db)

    @app.get("/notes/{sid}")
    def note(sid: str) -> dict:
        with orch.lock:
            return views.note_detail(orch.db, sid)

    @app.post("/notes/{sid}/seen")
    def note_seen(sid: str) -> dict:
        return orch.mark_seen(sid)

    @app.post("/errors/{code}/dismiss")
    def dismiss_error(code: str) -> dict:
        return orch.dismiss_error(code)

    @app.delete("/notes/{sid}", status_code=202)
    def delete_note(sid: str) -> dict:
        return orch.delete("note", sid)

    @app.get("/clips/{cid}/audio")
    def clip_audio(cid: str, request: Request) -> Response:
        with orch.lock:
            row = orch.db.one(
                "SELECT c.path, c.bytes, s.deleting FROM clip c JOIN session s ON s.sid = c.sid"
                " WHERE c.cid = ? AND c.sealed = 1",
                (cid,),
            )
        if row is None:
            raise ApiError(404, "not_found")
        if row["deleting"]:
            raise ApiError(410, "deletion_scheduled")
        path = orch.paths.clips / row["path"]
        if not path.is_file():
            raise ApiError(404, "not_found")
        size = path.stat().st_size
        start, end = 0, size - 1
        status = 200
        header = request.headers.get("range")
        if header:
            m = _RANGE.match(header.strip())
            if not m or (m.group(1) == "" and m.group(2) == ""):
                return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
            if m.group(1) == "":
                start = max(0, size - int(m.group(2)))
            else:
                start = int(m.group(1))
                if m.group(2) != "":
                    end = min(int(m.group(2)), size - 1)
            if start > end or start >= size:
                return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
            status = 206

        headers = {"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1), "Cache-Control": "no-store"}
        if status == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return StreamingResponse(file_blocks(path, start, end), status_code=status, media_type="audio/wav", headers=headers)

    @app.post("/jobs/{jid}/retry", status_code=202)
    def retry(jid: str) -> dict:
        return orch.retry_job(jid)

    # ------------------------------------------------------------------ history / deletion
    def _live() -> dict | None:
        s = orch.session
        if s is None:
            return None
        now = orch.clock.now_ms()
        return {"sid": s.sid, "active_ms": s.active_ms(now), "now_rel_ms": s.rel(now)}

    @app.get("/sessions")
    def history() -> list:
        with orch.lock:
            return views.history_list(orch.db, _live())

    @app.get("/sessions/{sid}")
    def history_detail(sid: str) -> dict:
        with orch.lock:
            return views.history_detail(orch.db, sid, _live())

    @app.delete("/sessions/{sid}", status_code=202)
    def delete_session(sid: str) -> dict:
        return orch.delete("session", sid)

    @app.delete("/data", status_code=202)
    def delete_all() -> dict:
        return orch.delete("all")

    @app.post("/shutdown")
    def shutdown() -> dict:
        if on_shutdown is not None:
            on_shutdown()
        return {"ok": True}

    return app
