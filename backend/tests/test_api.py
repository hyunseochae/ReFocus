"""Integration — local API contract, auth boundary, and the dev-only simulation routes (T-36)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from refocus import config, devtools
from refocus.api import create_app, file_blocks

from conftest import DOZE_MS, Rig
from test_jobs import good_note, transcribed

TOKEN = "k" * 48
AUTH = {config.AUTH_HEADER: TOKEN}


@pytest.fixture
def client(rig):
    rig.secrets.set("openai_api_key", "sk-test-0000000000000000")
    rig.executor.transcribe = transcribed
    rig.executor.summarize = good_note
    with TestClient(create_app(rig.orch, TOKEN), headers=AUTH) as c:
        c.rig = rig
        yield c


def test_every_route_requires_the_launch_secret(rig):
    with TestClient(create_app(rig.orch, TOKEN)) as anon:
        assert anon.get("/state").status_code == 401
        assert anon.get("/state", headers={config.AUTH_HEADER: "wrong"}).status_code == 401
        assert anon.post("/sessions", json={"recording": "permitted"}).status_code == 401
        assert anon.get("/clips/x/audio").status_code == 401
        with pytest.raises(Exception):
            with anon.websocket_connect("/events"):
                pass
        assert rig.db.scalar("SELECT COUNT(*) FROM session") == 0


def test_state_and_session_contract(client):
    snap = client.get("/state").json()
    assert snap["version"] == 1 and snap["phase"] == "IDLE" and snap["build"] == "release"
    assert set(snap) == {"version", "seq", "build", "phase", "session", "devices", "detection", "event", "jobs",
                         "calibration", "setup", "storage", "unseen_notes", "notice", "errors"}
    assert client.post("/sessions", json={"recording": "sometimes"}).status_code == 422  # input range
    assert client.post("/sessions/current/actions", json={"action": "pause"}).status_code == 404
    started = client.post("/sessions", json={"recording": "permitted", "external_summary": False}).json()
    sid = started["session"]["sid"]
    assert started["phase"] == "MONITORING"
    assert client.post("/sessions", json={"recording": "permitted"}).json()["session"]["sid"] == sid
    assert client.post(f"/sessions/{sid}/actions", json={"action": "resume"}).status_code == 409  # not allowed here
    assert client.post(f"/sessions/{sid}/actions", json={"action": "explode"}).status_code == 422
    assert client.post("/sessions/other/actions", json={"action": "pause"}).status_code == 404
    paused = client.post(f"/sessions/{sid}/actions", json={"action": "pause"}).json()
    assert paused["phase"] == "PAUSED" and paused["seq"] > started["seq"]
    assert client.post("/calibration/prepare").status_code == 409  # a session exists
    stopped = client.post("/sessions/current/actions", json={"action": "stop"}).json()
    assert stopped["phase"] == "IDLE"


def test_ack_errors_and_idempotency(client):
    rig = client.rig
    client.post("/sessions", json={"recording": "permitted"})
    rig.begin_audio()
    rig.run(3_000)
    rig.close_eyes(DOZE_MS)
    eid = rig.orch.event.eid
    assert client.post("/events/unknown/ack", json={"reason": "awake", "command_id": "a"}).status_code == 404
    assert client.post(f"/events/{eid}/ack", json={"reason": "asleep", "command_id": "a"}).status_code == 422
    first = client.post(f"/events/{eid}/ack", json={"reason": "awake", "command_id": "cmd-1"})
    again = client.post(f"/events/{eid}/ack", json={"reason": "false_alarm", "command_id": "cmd-1"})
    assert first.status_code == again.status_code == 200
    assert rig.events()[0]["reaction"] == "direct"


def test_note_audio_range_and_job_retry(client):
    rig = client.rig
    started = client.post("/sessions", json={"recording": "permitted", "external_summary": True}).json()
    sid = started["session"]["sid"]
    assert started["session"]["recorded_ms"] == 0
    rig.begin_audio()
    rig.run(3_000)
    rig.doze()
    rig.run(3_000)
    assert client.get("/state").json()["session"]["recorded_ms"] == 3_000 + DOZE_MS + 3_000
    assert client.get("/notes").json() == []  # nothing to open while the lecture is still being recorded
    assert client.post("/sessions/current/actions", json={"action": "stop"}).status_code == 200
    rig.run(300, frames=False)
    notes = client.get("/notes").json()
    assert [n["sid"] for n in notes] == [sid] and notes[0]["status"] == "ready" and notes[0]["dozed_count"] == 1
    assert "eid" not in notes[0]
    detail = client.get(f"/notes/{sid}").json()
    assert detail["clip"]["audio_url"] == f"refocus-media://clip/{detail['clip']['cid']}"
    assert "path" not in detail["clip"]  # file paths never leave the backend
    assert len(detail["dozed"]) == 1 and set(detail["dozed"][0]) == {
        "eid", "t0", "t1", "detected_utc", "closed_utc", "reason", "reaction"
    }
    assert all(set(s) == {"seg_id", "t0", "t1", "text", "flag", "dozed"} for s in detail["segments"])
    cid = detail["clip"]["cid"]
    whole = client.get(f"/clips/{cid}/audio")
    assert whole.status_code == 200 and whole.headers["content-type"] == "audio/wav"
    assert whole.headers["accept-ranges"] == "bytes" and whole.content[:4] == b"RIFF"
    assert len(whole.content) == 44 + (3_000 + DOZE_MS + 3_000) * 16 * 2
    part = client.get(f"/clips/{cid}/audio", headers={"Range": "bytes=44-1043"})
    assert part.status_code == 206 and len(part.content) == 1000
    assert part.headers["content-range"] == f"bytes 44-1043/{len(whole.content)}"
    assert part.content == whole.content[44:1044]
    tail = client.get(f"/clips/{cid}/audio", headers={"Range": "bytes=-10"})
    assert tail.status_code == 206 and tail.content == whole.content[-10:]
    assert client.get(f"/clips/{cid}/audio", headers={"Range": f"bytes={len(whole.content)}-"}).status_code == 416
    assert client.get("/clips/nope/audio").status_code == 404
    jid = detail["job"]["jid"]
    assert detail["job"]["sid"] == sid and "eid" not in detail["job"]
    assert client.post(f"/jobs/{jid}/retry").status_code == 409  # completed with a full note
    assert client.post("/jobs/nope/retry").status_code == 404
    client.post(f"/notes/{sid}/seen")
    assert client.get("/state").json()["unseen_notes"] == 0
    sessions = client.get("/sessions").json()
    assert len(sessions) == 1 and sessions[0]["event_count"] == 1 and sessions[0]["status"] == "stopped"
    assert sessions[0]["has_note"] is True
    history = client.get(f"/sessions/{sid}").json()
    assert history["has_note"] is True and history["clip"]["cid"] == cid and history["job"]["phase"] == "COMPLETED"
    assert history["events"][0]["reaction"] == "direct" and "has_note" not in history["events"][0]
    assert history["events"][0]["awake_ms"] == 0  # confirmed in the same instant: a real 0, not "unknown"
    assert client.delete("/events/anything").status_code in (404, 405)  # an event owns nothing to delete
    assert client.delete(f"/notes/{sid}").status_code == 202
    assert client.get(f"/notes/{sid}").status_code == 404
    kept = client.get(f"/sessions/{sid}").json()
    assert kept["has_note"] is False and kept["clip"] is None and len(kept["events"]) == 1  # the history stays
    assert client.delete(f"/sessions/{sid}").status_code == 202
    assert client.get("/sessions").json() == []


def test_a_half_read_recording_does_not_block_its_deletion(tmp_path):
    """A paused player, or a request dropped after a seek, stops reading in the middle of the
    response. That must not keep the recording open: on Windows an open file cannot be removed,
    and deleting the note would leave the recording on disk until a later retry (FR-31)."""
    data = bytes(range(256)) * 4096  # 1 MiB: four blocks
    path = tmp_path / "clip.wav"
    path.write_bytes(data)
    assert b"".join(file_blocks(path, 0, len(data) - 1)) == data
    assert b"".join(file_blocks(path, 10, 700_000)) == data[10:700_001]

    blocks = file_blocks(path, 10, len(data) - 1)
    first = next(blocks)
    assert first == data[10 : 10 + len(first)] and len(first) < len(data) - 10  # read only in part
    os.remove(path)  # refused by Windows while a stream held the file open
    assert not path.exists()
    assert list(blocks) == []  # the recording is gone: the stream ends, it does not fail


def test_a_running_session_cannot_be_deleted_through_the_api(client):
    sid = client.post("/sessions", json={"recording": "unknown", "external_summary": False}).json()["session"]["sid"]
    assert client.delete(f"/sessions/{sid}").status_code == 409
    assert client.delete(f"/notes/{sid}").status_code == 409
    assert client.delete("/data").status_code == 409


def test_only_a_report_of_something_over_can_be_dismissed_through_the_api(client):
    """DEC-057: reading takes the crash report off the list; a standing problem is refused."""
    assert client.post("/errors/crash_recovered/dismiss").json() == {"ok": True}  # nothing listed: still fine
    refused = client.post("/errors/camera_disconnected/dismiss")
    assert refused.status_code == 409 and refused.json()["code"] == "invalid_state"
    with TestClient(create_app(client.rig.orch, TOKEN)) as anon:
        assert anon.post("/errors/crash_recovered/dismiss").status_code == 401


def test_settings_secrets_and_mobile_test_endpoints(client):
    assert client.patch("/settings", json={"buffer_min": 10}).status_code == 422  # gone with the ring buffer
    assert client.patch("/settings", json={"retention_days": 2}).status_code == 422
    saved = client.patch("/settings", json={"sensitivity": "low", "retention_days": 30}).json()
    assert (saved["sensitivity"], saved["retention_days"]) == ("low", 30) and "buffer_min" not in saved
    view = client.put("/secrets/pushover_user_key", json={"value": "u" * 30}).json()
    assert view["masked"]["pushover_user_key"] == "••••••••uuuu"
    assert client.put("/secrets/unknown", json={"value": "x"}).status_code == 422
    assert client.delete("/secrets/pushover_user_key").json()["masked"]["pushover_user_key"] is None
    result = client.post("/mobile/test").json()
    assert result["request_ok"] is True and result["test_id"]
    assert client.get("/state").json()["setup"]["mobile_check"] == "request_ok"  # accepted is not delivered
    obs = {"test_id": result["test_id"], "displayed_on": "watch", "vibration": False, "device_model": "Watch SE2",
           "iphone_locked": True, "watch_worn": True, "focus_mode": False}
    assert client.post("/mobile/observations", json=obs).status_code == 200
    assert client.get("/state").json()["setup"]["mobile_check"] == "observed_no_vibration"  # no vibration = fail
    assert client.post("/mobile/observations", json={**obs, "vibration": True}).status_code == 200
    assert client.get("/state").json()["setup"]["mobile_check"] == "observed_ok"
    assert client.post("/mobile/observations", json={**obs, "eid": "x"}).status_code == 422
    assert client.post("/mobile/observations", json={**obs, "test_id": "missing"}).status_code == 404
    row = client.rig.db.one("SELECT COUNT(*) AS n, MIN(kind) AS kind FROM observation")
    assert row["n"] == 2 and row["kind"] == "button_test"


def test_websocket_sends_a_snapshot_then_changes(client):
    with client.websocket_connect("/events", headers=AUTH) as ws:
        first = ws.receive_json()
        assert first["type"] == "snapshot" and first["snapshot"]["phase"] == "IDLE"
        client.post("/sessions", json={"recording": "denied"})
        nxt = ws.receive_json()
        assert nxt["type"] == "snapshot" and nxt["snapshot"]["phase"] == "MONITORING"
        assert nxt["snapshot"]["seq"] > first["snapshot"]["seq"]


# ----------------------------------------------------------------------------- T-36
def test_t36_release_build_has_no_simulation_path(client):
    for path in ("/dev/status", "/dev/configure", "/dev/scenario"):
        assert client.get(path).status_code in (404, 405)
        assert client.post(path, json={}).status_code in (404, 405)
    assert client.get("/state").json()["build"] == "release"


def test_t36_release_process_never_imports_the_dev_module():
    code = (
        "import os, sys; os.environ.pop('REFOCUS_BUILD', None);"
        "import refocus.server, refocus.api, refocus.orchestrator, refocus.config as c;"
        "print(c.build_mode(), 'refocus.devtools' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=Path(__file__).parent.parent)
    assert out.stdout.split() == ["release", "False"], out.stderr


def test_t36_dev_build_simulates_end_to_end_without_real_evidence(tmp_path):
    rig = Rig(tmp_path, build="dev")
    app = create_app(rig.orch, TOKEN)
    tools = devtools.DevTools(rig.orch, rig.clock, None)
    devtools.install(app, tools)
    with TestClient(app, headers=AUTH) as client:
        status = client.get("/dev/status").json()
        assert status == {"enabled": True, "sim_camera": False, "sim_mic": False, "api_stub": True, "scenario": "awake"}
        assert rig.orch.push is tools.stub_push  # network blocked by default
        status = client.post("/dev/configure", json={"sim_camera": True, "sim_mic": True}).json()
        assert status["sim_camera"] and status["sim_mic"]
        assert rig.orch.stub_flags == {"api": True, "stt": True}
        assert client.post("/dev/scenario", json={"scenario": "moonwalk"}).status_code == 422
        assert client.post("/dev/scenario", json={"scenario": "eyes_closed"}).json()["scenario"] == "eyes_closed"
        # A push "test" answered by the stub can never be recorded as a real-device observation.
        test_id = client.post("/mobile/test").json()["test_id"]
        obs = {"test_id": test_id, "displayed_on": "iphone", "vibration": True, "device_model": "iPhone 14 Pro",
               "iphone_locked": True, "watch_worn": None, "focus_mode": False}
        refused = client.post("/mobile/observations", json=obs)
        assert refused.status_code == 409 and refused.json()["code"] == "simulated_evidence"
        assert rig.db.scalar("SELECT COUNT(*) FROM observation") == 0
        assert rig.db.one("SELECT simulated FROM mobile_test")["simulated"] == 1
    tools.sim_camera.close()
    tools.sim_mic.close()
    rig.orch.shutdown()
    rig.db.close()
