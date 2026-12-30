"""Integration — the session's recovery job with injected executors. T-25, T-26, T-27, T-28, T-29 (marks), T-34.

Since DECISION DEC-048 a job belongs to a session: the whole recording is transcribed once
when the session stops and, with consent, summarised once. The note shows where the user
dozed; that is worked out locally and never sent."""

from __future__ import annotations

import json

import pytest

from refocus import config, views
from refocus.clock import iso
from refocus.errors import ApiError
from refocus.summary import build_request, estimate_request_usd

from conftest import DOZE_MS

SEGMENTS = [
    {"t0": 0, "t1": 2000, "text": "선점형 스케줄링을 설명합니다.", "flag": "ok"},
    {"t0": 2000, "t1": 4000, "text": "라운드 로빈은 시간 할당량을 씁니다.", "flag": "uncertain"},
    {"t0": 4000, "t1": 5000, "text": "예를 들어 할당량이 10밀리초입니다.", "flag": "ok"},
]


def transcribed(_req) -> dict:
    return {"ok": True, "segments": [dict(s) for s in SEGMENTS]}


def good_note(req) -> dict:
    ids = [s["id"] for s in req["segments"]]
    note = {
        "title": "스케줄링 기초",
        "topic": {"label": "", "text": "프로세스 스케줄링", "evidence": [ids[0]]},
        "summary": [{"label": "", "text": "선점형과 라운드 로빈을 다뤘다.", "evidence": ids[:2]}],
        "concepts": [{"label": "라운드 로빈", "text": "시간 할당량 기반", "evidence": [ids[1]]}],
        "terms": [],
        "principles": [],
        "examples": [{"label": "", "text": "할당량 10밀리초", "evidence": [ids[2]]}],
        "prerequisites": [],
    }
    return outcome("ok", note=note, input_tokens=400, output_tokens=120)


def outcome(kind: str, **kw) -> dict:
    return {"ok": True, "outcome": {"kind": kind, "model": "test-model", **kw}}


def record_sessions(rig, n: int = 1) -> list[str]:
    """n recorded sessions, each from start to stop with one dozed range -> n sealed
    recordings and n queued jobs."""
    return [rig.record_session() for _ in range(n)]


def revoke_summary_consent(rig, sid: str) -> None:
    """After the session has stopped there is no session to change consent on; the stored
    permission is what the job reads right before it sends."""
    rig.db.execute(
        "UPDATE consent SET revoked_at = ? WHERE sid = ? AND permission = 'external_summary'",
        (iso(rig.clock.utc_now()), sid),
    )


@pytest.fixture
def ready(rig):
    rig.secrets.set("openai_api_key", "sk-test-0000000000000000")
    rig.executor.transcribe = transcribed
    rig.executor.summarize = good_note
    return rig


def ops(rig) -> list[str]:
    return [c["op"] for c in rig.executor.calls]


# ----------------------------------------------------------------------------- T-25
def test_t25_nothing_is_processed_until_the_session_stops_then_one_job_does_it_all(ready):
    rig = ready
    rig.start(external=True)
    sid = rig.orch.session.sid
    rig.run(4_000)
    rig.doze()
    rig.run(4_000)
    assert rig.jobs() == [] and rig.executor.calls == []  # no transcription while the lecture runs
    assert views.notes_list(rig.db) == []  # and no note yet
    rig.stop()
    assert ops(rig) == ["transcribe", "summarize"]  # the whole recording, once each
    (job,) = rig.jobs()
    assert (job["sid"], job["phase"], job["variant"]) == (sid, "COMPLETED", "full")
    clip = rig.clip(sid)
    assert clip["sealed"] == 1 and clip["partial"] == 0 and clip["sha256"]
    assert rig.executor.calls[0]["wav"].endswith(clip["path"])


def test_t25_the_next_session_is_detected_and_recorded_while_a_job_runs(ready):
    rig = ready
    rig.executor.hold = True  # the worker stays busy
    rig.start(external=True)
    first, second = record_sessions(rig, 2)
    jobs = {j["sid"]: j for j in rig.jobs()}
    assert jobs[first]["phase"] == "TRANSCRIBING" and jobs[second]["phase"] == "PENDING"
    rig.start(external=True)  # a third lecture begins while the first is still being transcribed
    rig.run(3_000)
    assert rig.phase == "MONITORING" and rig.orch.session.recorder.samples == 3 * 16_000
    rig.doze(answer=None)
    assert rig.phase == "ALERTING"  # detection never waits for the queue
    snap = rig.orch.snapshot()
    assert [j["phase"] for j in snap["jobs"]] == ["TRANSCRIBING", "PENDING"]
    # Same session + revision -> the same single job.
    assert rig.orch.jobs.enqueue(first) == jobs[first]["jid"]
    assert rig.db.scalar("SELECT COUNT(*) FROM job WHERE sid = ?", (first,)) == 1
    # Concurrency 1: the second job starts only after the first finishes.
    assert len(rig.executor.calls) == 1
    rig.executor.release()
    rig.run(200)
    assert ops(rig)[:2] == ["transcribe", "summarize"]


def test_t25_more_than_three_waiting_jobs_go_to_manual_retry(ready):
    rig = ready
    rig.executor.hold = True
    rig.start(external=True)
    sids = record_sessions(rig, 5)
    phases = [rig.db.one("SELECT * FROM job WHERE sid = ?", (s,)) for s in sids]
    assert [p["phase"] for p in phases] == ["TRANSCRIBING", "PENDING", "PENDING", "PENDING", "FAILED"]
    assert phases[4]["error_code"] == "queue_overflow" and phases[4]["failed_stage"] == "PENDING"
    assert (rig.paths.clips / rig.clip(sids[4])["path"]).is_file()  # the recording is kept for a manual retry
    assert rig.orch.snapshot()["notice"]["code"] == "queue_overflow"


# ----------------------------------------------------------------------------- T-26
def test_t26_silence_means_no_content_and_zero_summary_requests(ready):
    rig = ready
    rig.executor.transcribe = lambda req: {"ok": True, "segments": []}
    rig.start(external=True)
    (sid,) = record_sessions(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["variant"]) == ("COMPLETED", "no_speech")
    assert ops(rig) == ["transcribe"]
    detail = views.note_detail(rig.db, sid)
    assert detail["segments"] == [] and detail["note"] is None and detail["status"] == "ready"


def test_t26_segments_are_time_ordered_and_inside_the_file(ready):
    rig = ready
    rig.executor.transcribe = lambda req: {
        "ok": True,
        "segments": [
            {"t0": 3000, "t1": 4000, "text": "둘째", "flag": "ok"},
            {"t0": 0, "t1": 1500, "text": "첫째", "flag": "ok"},
            {"t0": 4000, "t1": 9_999_999, "text": "끝을 넘는 구간", "flag": "uncertain"},
            {"t0": 9_999_999, "t1": 9_999_999, "text": "범위 밖", "flag": "ok"},
            {"t0": 100, "t1": 200, "text": "   ", "flag": "ok"},
        ],
    }
    rig.start()
    (sid,) = record_sessions(rig)
    detail = views.note_detail(rig.db, sid)
    duration = detail["clip"]["duration_ms"]
    assert [s["text"] for s in detail["segments"]] == ["첫째", "둘째", "끝을 넘는 구간"]
    assert all(0 <= s["t0"] < s["t1"] <= duration for s in detail["segments"])
    assert detail["segments"][2]["flag"] == "uncertain"


def test_t26_only_ids_and_text_are_sent_never_audio_and_never_where_the_user_dozed(ready):
    rig = ready
    rig.start(external=True)
    (sid,) = record_sessions(rig)
    assert views.note_detail(rig.db, sid)["dozed"]  # there is a dozed range to leak
    request = next(c for c in rig.executor.calls if c["op"] == "summarize")
    assert "wav" not in request
    assert all(set(s) == {"id", "text", "uncertain"} for s in request["segments"])
    body = build_request("m", request["segments"])
    assert body["store"] is False and "tools" not in body and "attachments" not in body
    text = json.dumps(body, ensure_ascii=False)
    assert ".wav" not in text and "clips" not in text
    assert "dozed" not in text and "t0" not in text and sid not in text  # no marks, times or session id


def test_t26_missing_model_and_stt_failure_keep_the_audio(ready):
    rig = ready
    rig.executor.transcribe = lambda req: {"ok": False, "error": "stt_model_missing"}
    rig.start()
    (sid,) = record_sessions(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["failed_stage"], job["error_code"]) == ("FAILED", "TRANSCRIBING", "stt_model_missing")
    detail = views.note_detail(rig.db, sid)
    assert detail["status"] == "failed" and detail["clip"] is not None


# ----------------------------------------------------------------------------- T-27
def test_t27_consent_off_sends_nothing_and_gives_transcript_only(ready):
    rig = ready
    rig.start(external=False)
    (sid,) = record_sessions(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["variant"]) == ("COMPLETED", "transcript_only")
    assert ops(rig) == ["transcribe"]
    detail = views.note_detail(rig.db, sid)
    assert detail["note"] is None and len(detail["segments"]) == 3 and detail["variant"] == "transcript_only"


def test_t27_consent_withdrawn_during_the_session_means_no_summary_at_its_end(ready):
    rig = ready
    rig.start(external=True)
    rig.run(3_000)
    rig.orch.update_consent(external_summary=False)
    rig.run(3_000)
    rig.stop()
    assert ops(rig) == ["transcribe"]
    assert rig.jobs()[0]["variant"] == "transcript_only"


def test_t27_consent_is_checked_right_before_sending(ready):
    rig = ready
    rig.executor.hold = True
    rig.start(external=True)
    (sid,) = record_sessions(rig)
    revoke_summary_consent(rig, sid)  # while the recording is still being transcribed
    rig.executor.release()
    rig.run(200)
    assert ops(rig) == ["transcribe"]
    assert rig.jobs()[0]["variant"] == "transcript_only"


def test_t27_fabricated_segment_id_never_completes(ready):
    rig = ready

    def fake_ids(req):
        result = good_note(req)
        result["outcome"]["note"]["summary"][0]["evidence"] = ["deadbeef-999"]
        return result

    rig.executor.summarize = fake_ids
    rig.start(external=True)
    (sid,) = record_sessions(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["failed_stage"], job["error_code"]) == ("FAILED", "SUMMARIZING", "summary_evidence")
    assert rig.db.scalar("SELECT COUNT(*) FROM note") == 0
    assert views.note_detail(rig.db, sid)["note"] is None


def test_t27_items_without_evidence_are_hidden_not_shown(ready):
    rig = ready

    def unsupported(req):
        result = good_note(req)
        note = result["outcome"]["note"]
        note["principles"] = [{"label": "", "text": "강의에 없던 사실", "evidence": []}]
        note["terms"] = [{"label": "CFS", "text": "", "evidence": [req["segments"][0]["id"]]}]
        return result

    rig.executor.summarize = unsupported
    rig.start(external=True)
    (sid,) = record_sessions(rig)
    detail = views.note_detail(rig.db, sid)
    assert detail["hidden_count"] == 2
    assert detail["note"]["principles"] == [] and detail["note"]["terms"] == []
    valid = {s["seg_id"] for s in detail["segments"]}
    for section in ("summary", "concepts", "examples"):
        for item in detail["note"][section]:
            assert item["evidence"] and set(item["evidence"]) <= valid
    assert detail["title"] == "스케줄링 기초" and detail["model"] == "test-model"


def test_t27_model_refusal_completes_with_the_local_transcript(ready):
    rig = ready
    rig.executor.summarize = lambda req: outcome("refused")
    rig.start(external=True)
    record_sessions(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["variant"]) == ("COMPLETED", "transcript_only")


# ----------------------------------------------------------------------------- T-28
def test_t28_one_note_per_session_newest_first_with_a_badge(ready):
    rig = ready
    rig.start(external=True)
    (first,) = record_sessions(rig)
    rig.clock.advance(60_000)
    (second,) = record_sessions(rig)
    notes = views.notes_list(rig.db)
    assert [n["sid"] for n in notes] == [second, first]
    assert all(n["status"] == "ready" and n["variant"] == "full" and not n["seen"] for n in notes)
    assert all(n["dozed_count"] == 1 for n in notes)
    assert rig.orch.snapshot()["unseen_notes"] == 2
    rig.orch.mark_seen(second)
    assert rig.orch.snapshot()["unseen_notes"] == 1
    assert views.notes_list(rig.db)[0]["seen"] is True


def test_t28_a_session_without_a_recording_has_no_note(ready):
    rig = ready
    rig.start(recording="unknown")
    rig.run(3_000)
    rig.doze()
    rig.stop()
    assert views.notes_list(rig.db) == [] and rig.jobs() == [] and rig.clips() == []
    assert rig.executor.calls == []
    assert len(rig.events()) == 1  # the event is in the history all the same


def test_t28_a_lecture_without_any_dozing_still_gets_its_note(ready):
    rig = ready
    rig.start(external=True)
    sid = rig.record_session(doze=False)
    detail = views.note_detail(rig.db, sid)
    assert detail["status"] == "ready" and detail["dozed"] == [] and detail["dozed_count"] == 0
    assert not any(s["dozed"] for s in detail["segments"])


# ----------------------------------------------------------------------------- T-29 (marks)
def lecture(*spans: tuple[int, int]) -> dict:
    return {"ok": True, "segments": [{"t0": a, "t1": b, "text": f"{a}~{b}", "flag": "ok"} for a, b in spans]}


def test_t29_the_dozed_range_is_marked_on_the_transcript(ready):
    rig = ready
    rig.executor.transcribe = lambda req: lecture((0, 4_000), (9_000, 10_500), (40_000, 42_000), (71_000, 73_000))
    rig.start()
    sid = rig.orch.session.sid
    rig.run(10_000)
    eid = rig.doze()  # eyes shut from 10.05 s, confirmed a minute later at 70.05 s, answered at once
    rig.run(6_000)
    rig.stop()
    detail = views.note_detail(rig.db, sid)
    (r,) = detail["dozed"]
    # From the start of the minute that was confirmed, not from the confirmation at its end.
    assert (r["eid"], r["t0"], r["t1"]) == (eid, 10_050, 10_000 + DOZE_MS)
    assert (r["reason"], r["reaction"]) == ("eye_closure", "direct")
    assert [s["dozed"] for s in detail["segments"]] == [False, True, True, False]
    assert detail["dozed_count"] == 1 and detail["clip"]["duration_ms"] == 10_000 + DOZE_MS + 6_000


def test_t29_a_long_doze_is_marked_until_the_user_was_awake_again(ready):
    rig = ready
    rig.executor.transcribe = lambda req: lecture((0, 4_000), (6_000, 20_000), (100_000, 101_000))
    rig.start()
    sid = rig.orch.session.sid
    rig.run(5_000)
    rig.doze(answer=None)  # eyes shut from 5.05 s, confirmed at 65.05 s, no answer
    rig.close_eyes(20_000)  # still dozing through the alerts
    rig.run(config.AWAKE_HOLD_MS + 100)  # eyes open: awake estimated
    rig.run(15_000)
    rig.stop()
    (r,) = views.note_detail(rig.db, sid)["dozed"]
    still_shut = 5_000 + DOZE_MS + 20_000
    assert r["t0"] == 5_050 and still_shut < r["t1"] <= still_shut + config.AWAKE_HOLD_MS + 100
    assert r["reaction"] == "estimated"
    assert [s["dozed"] for s in views.note_detail(rig.db, sid)["segments"]] == [False, True, False]


def test_t29_a_false_alarm_is_not_a_dozed_range(ready):
    rig = ready
    rig.start()
    sid = rig.orch.session.sid
    rig.run(5_000)
    rig.doze(answer="false_alarm")
    rig.run(3_000)
    rig.stop()
    detail = views.note_detail(rig.db, sid)
    assert detail["dozed"] == [] and not any(s["dozed"] for s in detail["segments"])
    assert views.history_detail(rig.db, sid)["events"][0]["reaction"] == "false_alarm"  # still in the history
    assert rig.clip(sid)["samples"] == (5_000 + DOZE_MS + 3_000) * 16  # and nothing was cut out of the recording


def test_t29_positions_are_in_the_recording_not_on_the_clock(ready):
    """A pause is a gap: what is said after it sits right behind what was said before it."""
    rig = ready
    rig.executor.transcribe = lambda req: lecture((0, 5_000), (5_000, 8_000), (8_000, 11_000))
    rig.start()
    sid = rig.orch.session.sid
    rig.run(5_000)
    rig.orch.session_action(None, "pause")
    rig.run(60_000, frames=False, audio=False)  # a minute's break
    rig.resume()
    rig.run(3_000)
    rig.doze()  # from 68.05 s after the start on the clock = 8.05 s into the recording
    rig.run(1_000)
    rig.stop()
    detail = views.note_detail(rig.db, sid)
    assert detail["clip"]["duration_ms"] == 5_000 + 3_000 + DOZE_MS + 1_000
    assert detail["clip"]["gaps"] == [{"at_ms": 5_000, "duration_ms": 60_000}]
    (r,) = detail["dozed"]
    assert (r["t0"], r["t1"]) == (8_050, 8_000 + DOZE_MS)
    assert [s["dozed"] for s in detail["segments"]] == [False, False, True]


def test_t29_dozing_while_nothing_was_recorded_has_no_position(ready):
    rig = ready
    rig.start()
    sid = rig.orch.session.sid
    rig.run(4_000)
    rig.orch.on_mic_lost()  # the microphone drops out
    rig.run(1_000, audio=False)
    rig.doze()
    rig.run(1_000, audio=False)
    rig.orch.on_audio_start(rig.clock.now_ms())  # and comes back
    rig.run(2_000)
    rig.stop()
    detail = views.note_detail(rig.db, sid)
    assert detail["dozed"] == [] and detail["dozed_count"] == 0  # no words were recorded to mark
    assert len(views.history_detail(rig.db, sid)["events"]) == 1
    (gap,) = detail["clip"]["gaps"]
    assert gap["at_ms"] == 4_000 and gap["duration_ms"] == 1_000 + DOZE_MS + 1_000  # never filled with silence


def test_t29_the_range_starts_where_the_minute_began_for_a_head_down_doze_too(ready):
    rig = ready
    rig.start()
    sid = rig.orch.session.sid
    rig.run(4_000)
    minute = config.SLEEP_CONFIRM_MS
    rig.run(minute + 1_000, ear=0.018, pitch=16.8, idle=60_000)  # head down with hidden lids, hands off
    assert rig.phase == "ALERTING" and rig.orch.event.reason == "head_down"
    rig.orch.ack(rig.orch.event.eid, "awake", "cmd-up")
    rig.stop()
    (e,) = rig.events()
    assert e["onset_ms"] == 4_050 and e["detected_ms"] - e["onset_ms"] == minute
    (r,) = views.note_detail(rig.db, sid)["dozed"]
    assert r["t1"] - r["t0"] >= minute and r["reason"] == "head_down"


# ----------------------------------------------------------------------------- T-34
def test_t34_503_then_success_reuses_the_single_transcript(ready):
    rig = ready
    answers = [outcome("retryable", status=503), None]
    rig.executor.summarize = lambda req: answers.pop(0) or good_note(req)
    rig.start(external=True)
    record_sessions(rig)
    job = rig.jobs()[0]
    assert job["phase"] == "SUMMARIZING" and job["error_code"] == "summary_server" and job["retry_at_utc"]
    rig.run(4_500)
    assert ops(rig) == ["transcribe", "summarize"]  # not before the 5 s delay
    rig.run(1_000)
    assert ops(rig) == ["transcribe", "summarize", "summarize"]
    job = rig.jobs()[0]
    assert (job["phase"], job["variant"], job["error_code"]) == ("COMPLETED", "full", None)
    assert rig.db.scalar("SELECT COUNT(*) FROM segment") == 3


def test_t34_retry_delays_5_then_30_and_at_most_two_retries(ready):
    rig = ready
    rig.executor.summarize = lambda req: outcome("retryable", status=429)
    rig.start(external=True)
    record_sessions(rig)
    rig.run(5_200)
    assert ops(rig).count("summarize") == 2
    rig.run(29_000, step=200)
    assert ops(rig).count("summarize") == 2
    rig.run(1_500)
    assert ops(rig).count("summarize") == 3
    rig.run(120_000, step=200)
    assert ops(rig).count("summarize") == 3  # 1 try + 2 automatic retries, then stop
    job = rig.jobs()[0]
    assert (job["phase"], job["failed_stage"], job["error_code"]) == ("FAILED", "SUMMARIZING", "summary_rate_limited")


def test_t34_retry_after_header_wins_over_the_default_delay(ready):
    rig = ready
    answers = [outcome("retryable", status=429, retry_after_s=12.0), None]
    rig.executor.summarize = lambda req: answers.pop(0) or good_note(req)
    rig.start(external=True)
    record_sessions(rig)
    rig.run(11_000, step=200)
    assert ops(rig).count("summarize") == 1
    rig.run(1_500)
    assert ops(rig).count("summarize") == 2


@pytest.mark.parametrize(
    "kind,code",
    [("auth", "summary_auth"), ("format", "summary_format"), ("response_lost", "summary_response_lost")],
)
def test_t34_auth_format_and_lost_response_are_never_retried_automatically(ready, kind, code):
    rig = ready
    rig.executor.summarize = lambda req: outcome(kind)
    rig.start(external=True)
    record_sessions(rig)
    rig.run(120_000, step=200)
    assert ops(rig).count("summarize") == 1
    job = rig.jobs()[0]
    assert (job["phase"], job["failed_stage"], job["error_code"]) == ("FAILED", "SUMMARIZING", code)


def test_t34_consent_and_budget_are_rechecked_before_every_attempt(ready):
    rig = ready
    rig.executor.summarize = lambda req: outcome("retryable", status=503)
    rig.start(external=True)
    (sid,) = record_sessions(rig)
    revoke_summary_consent(rig, sid)  # during the back-off
    rig.run(6_000)
    assert ops(rig).count("summarize") == 1
    assert rig.jobs()[0]["variant"] == "transcript_only"


def test_t34_budget_cap_blocks_the_request_before_sending(ready):
    rig = ready
    rig.db.execute(
        "INSERT INTO usage(month, requests, input_tokens, output_tokens, cost_usd) VALUES (?, 300, 0, 0, 2.995)",
        (rig.orch.jobs.month_key(),),
    )
    rig.start(external=True)
    record_sessions(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["error_code"]) == ("FAILED", "summary_budget")
    assert ops(rig) == ["transcribe"]


def test_t34_the_budget_check_counts_the_size_of_a_whole_lecture(ready):
    rig = ready
    short = [{"id": f"s-{i:04d}", "text": "짧은 문장입니다.", "uncertain": False} for i in range(3)]
    hour = [{"id": f"s-{i:04d}", "text": "한 시간짜리 강의의 한 구간입니다. " * 4, "uncertain": False} for i in range(900)]
    assert estimate_request_usd(short) >= config.ESTIMATED_REQUEST_USD
    assert estimate_request_usd(hour) > 3 * estimate_request_usd(short)
    # A month's budget that a short request fits into and an hour's lecture does not.
    rig.db.set_setting("monthly_budget_usd", round(estimate_request_usd(short) + 0.001, 4))
    rig.executor.transcribe = lambda req: {
        "ok": True,
        "segments": [{"t0": i * 5, "t1": i * 5 + 5, "text": s["text"], "flag": "ok"} for i, s in enumerate(hour)],
    }
    rig.start(external=True)
    record_sessions(rig)
    assert (rig.jobs()[0]["phase"], rig.jobs()[0]["error_code"]) == ("FAILED", "summary_budget")
    assert ops(rig) == ["transcribe"]  # nothing was sent


def test_t34_usage_is_accumulated_per_month(ready):
    rig = ready
    rig.start(external=True)
    record_sessions(rig)
    row = rig.db.one("SELECT * FROM usage")
    assert (row["requests"], row["input_tokens"], row["output_tokens"]) == (1, 400, 120)
    assert row["cost_usd"] == pytest.approx(400 / 1e6 * 1.0 + 120 / 1e6 * 5.0)


def test_t34_missing_key_fails_at_the_summary_stage_and_manual_retry_resumes_there(ready):
    rig = ready
    rig.secrets.clear("openai_api_key")
    rig.start(external=True)
    (sid,) = record_sessions(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["failed_stage"], job["error_code"]) == ("FAILED", "SUMMARIZING", "summary_auth")
    assert views.note_detail(rig.db, sid)["segments"]  # the transcript is kept
    rig.secrets.set("openai_api_key", "sk-test-1111111111111111")
    view = rig.orch.retry_job(job["jid"])
    assert view["phase"] == "PENDING"
    with pytest.raises(ApiError) as e:
        rig.orch.retry_job(job["jid"])  # already queued
    assert (e.value.status, e.value.code) == (409, "job_in_progress")
    rig.run(200)
    assert ops(rig) == ["transcribe", "summarize"]  # the transcript was not redone
    assert rig.jobs()[0]["phase"] == "COMPLETED" and rig.jobs()[0]["attempt"] == 2
    with pytest.raises(ApiError) as e:
        rig.orch.retry_job("nope")
    assert e.value.status == 404


def test_t34_worker_death_during_summary_is_treated_as_a_lost_response(ready):
    rig = ready
    rig.executor.summarize = lambda req: {"ok": False, "error": "worker_died"}
    rig.start(external=True)
    record_sessions(rig)
    rig.run(60_000, step=200)
    job = rig.jobs()[0]
    assert job["error_code"] == "summary_response_lost" and ops(rig).count("summarize") == 1
