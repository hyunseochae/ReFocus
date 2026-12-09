"""Integration — local API contract, auth boundary, and the dev-only simulation routes (T-36)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from refocus import config, devtools
from refocus.api import create_app

from conftest import Rig
from test_jobs import good_note, record_event, transcribed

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
    rig.close_eyes(2_050)
    eid = rig.orch.event.eid
    assert client.post("/events/unknown/ack", json={"reason": "awake", "command_id": "a"}).status_code == 404
    assert client.post(f"/events/{eid}/ack", json={"reason": "asleep", "command_id": "a"}).status_code == 422
    first = client.post(f"/events/{eid}/ack", json={"reason": "awake", "command_id": "cmd-1"})
    again = client.post(f"/events/{eid}/ack", json={"reason": "false_alarm", "command_id": "cmd-1"})
    assert first.status_code == again.status_code == 200
    assert rig.events()[0]["reaction"] == "direct"


def test_note_audio_range_and_job_retry(client):
    rig = client.rig
    client.post("/sessions", json={"recording": "permitted", "external_summary": True})
    rig.begin_audio()
    (eid,) = record_event(rig)
    notes = client.get("/notes").json()
    assert [n["eid"] for n in notes] == [eid] and notes[0]["status"] == "ready"
    detail = client.get(f"/notes/{eid}").json()
    assert detail["clip"]["audio_url"] == f"refocus-media://clip/{detail['clip']['cid']}"
    assert "path" not in detail["clip"]  # file paths never leave the backend
    cid = detail["clip"]["cid"]
    whole = client.get(f"/clips/{cid}/audio")
    assert whole.status_code == 200 and whole.headers["content-type"] == "audio/wav"
    assert whole.headers["accept-ranges"] == "bytes" and whole.content[:4] == b"RIFF"
    part = client.get(f"/clips/{cid}/audio", headers={"Range": "bytes=44-1043"})
    assert part.status_code == 206 and len(part.content) == 1000
    assert part.headers["content-range"] == f"bytes 44-1043/{len(whole.content)}"
    assert part.content == whole.content[44:1044]
    tail = client.get(f"/clips/{cid}/audio", headers={"Range": "bytes=-10"})
    assert tail.status_code == 206 and tail.content == whole.content[-10:]
    assert client.get(f"/clips/{cid}/audio", headers={"Range": f"bytes={len(whole.content)}-"}).status_code == 416
    assert client.get("/clips/nope/audio").status_code == 404
    jid = detail["job"]["jid"]
    assert client.post(f"/jobs/{jid}/retry").status_code == 409  # completed with a full note
    assert client.post("/jobs/nope/retry").status_code == 404
    client.post(f"/notes/{eid}/seen")
    assert client.get("/state").json()["unseen_notes"] == 0
    sessions = client.get("/sessions").json()
    assert len(sessions) == 1 and sessions[0]["event_count"] == 1 and sessions[0]["status"] == "active"
    history = client.get(f"/sessions/{sessions[0]['sid']}").json()
    assert history["events"][0]["has_note"] is True and history["events"][0]["reaction"] == "direct"
    assert history["events"][0]["awake_ms"] == 0  # confirmed in the same instant: a real 0, not "unknown"
    assert client.delete(f"/sessions/{sessions[0]['sid']}").status_code == 409  # still active
    assert client.delete(f"/events/{eid}").status_code == 202
    assert client.get(f"/notes/{eid}").status_code == 404


def test_settings_secrets_and_mobile_test_endpoints(client):
    assert client.patch("/settings", json={"buffer_min": 3}).status_code == 422
    assert client.patch("/settings", json={"buffer_min": 15, "retention_days": 30}).json()["buffer_min"] == 15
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
