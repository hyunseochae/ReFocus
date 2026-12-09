"""Integration — recovery jobs with injected executors. T-25, T-26, T-27, T-28, T-34."""

from __future__ import annotations

import json

import pytest

from refocus import views
from refocus.errors import ApiError

from conftest import EAR_CLOSED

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


def record_event(rig, n: int = 1) -> list[str]:
    """Confirm + direct awake confirmation -> sealed clip and a queued job, n times."""
    eids = []
    for i in range(n):
        rig.run(61_000 if i else 3_000, step=200)
        rig.run(100)
        rig.close_eyes(2_050)
        eid = rig.orch.event.eid
        rig.orch.ack(eid, "awake", f"cmd-{eid}")
        rig.run(600)
        eids.append(eid)
    return eids


@pytest.fixture
def ready(rig):
    rig.secrets.set("openai_api_key", "sk-test-0000000000000000")
    rig.executor.transcribe = transcribed
    rig.executor.summarize = good_note
    return rig


def ops(rig) -> list[str]:
    return [c["op"] for c in rig.executor.calls]


# ----------------------------------------------------------------------------- T-25
def test_t25_detection_and_capture_continue_while_a_job_runs(ready):
    rig = ready
    rig.executor.hold = True  # the worker stays busy
    rig.start(external=True)
    first, second = record_event(rig, 2)
    jobs = {j["eid"]: j for j in rig.jobs()}
    assert jobs[first]["phase"] == "TRANSCRIBING" and jobs[second]["phase"] == "PENDING"
    assert rig.orch.ring.total_samples > 0 and rig.phase == "MONITORING"
    snap = rig.orch.snapshot()
    assert [j["phase"] for j in snap["jobs"]] == ["TRANSCRIBING", "PENDING"]
    # Same event + revision -> the same single job.
    assert rig.orch.jobs.enqueue(first) == jobs[first]["jid"]
    assert rig.db.scalar("SELECT COUNT(*) FROM job WHERE eid = ?", (first,)) == 1
    # Concurrency 1: the second job starts only after the first finishes.
    assert len(rig.executor.calls) == 1
    rig.executor.release()
    rig.run(200)
    assert ops(rig) == ["transcribe", "summarize"]


def test_t25_more_than_three_waiting_jobs_go_to_manual_retry(ready):
    rig = ready
    rig.executor.hold = True
    rig.start(external=True)
    eids = record_event(rig, 5)
    phases = [rig.db.one("SELECT * FROM job WHERE eid = ?", (e,)) for e in eids]
    assert [p["phase"] for p in phases] == ["TRANSCRIBING", "PENDING", "PENDING", "PENDING", "FAILED"]
    assert phases[4]["error_code"] == "queue_overflow" and phases[4]["failed_stage"] == "PENDING"
    assert (rig.paths.clips / rig.db.one("SELECT path FROM clip WHERE eid = ?", (eids[4],))["path"]).is_file()
    assert rig.orch.snapshot()["notice"]["code"] == "queue_overflow"
    assert rig.phase == "MONITORING"  # the detection pipeline never waits for the queue


# ----------------------------------------------------------------------------- T-26
def test_t26_silence_means_no_content_and_zero_summary_requests(ready):
    rig = ready
    rig.executor.transcribe = lambda req: {"ok": True, "segments": []}
    rig.start(external=True)
    (eid,) = record_event(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["variant"]) == ("COMPLETED", "no_speech")
    assert ops(rig) == ["transcribe"]
    detail = views.note_detail(rig.db, eid)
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
    (eid,) = record_event(rig)
    detail = views.note_detail(rig.db, eid)
    duration = detail["clip"]["duration_ms"]
    assert [s["text"] for s in detail["segments"]] == ["첫째", "둘째", "끝을 넘는 구간"]
    assert all(0 <= s["t0"] < s["t1"] <= duration for s in detail["segments"])
    assert detail["segments"][2]["flag"] == "uncertain"


def test_t26_only_ids_and_text_are_sent_never_audio(ready):
    rig = ready
    rig.start(external=True)
    record_event(rig)
    request = next(c for c in rig.executor.calls if c["op"] == "summarize")
    assert "wav" not in request
    assert all(set(s) == {"id", "text", "uncertain"} for s in request["segments"])
    from refocus.summary import build_request

    body = build_request("m", request["segments"])
    assert body["store"] is False and "tools" not in body and "attachments" not in body
    text = json.dumps(body, ensure_ascii=False)
    assert ".wav" not in text and "clips" not in text


def test_t26_missing_model_and_stt_failure_keep_the_audio(ready):
    rig = ready
    rig.executor.transcribe = lambda req: {"ok": False, "error": "stt_model_missing"}
    rig.start()
    (eid,) = record_event(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["failed_stage"], job["error_code"]) == ("FAILED", "TRANSCRIBING", "stt_model_missing")
    detail = views.note_detail(rig.db, eid)
    assert detail["status"] == "failed" and detail["clip"] is not None


# ----------------------------------------------------------------------------- T-27
def test_t27_consent_off_sends_nothing_and_gives_transcript_only(ready):
    rig = ready
    rig.start(external=False)
    (eid,) = record_event(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["variant"]) == ("COMPLETED", "transcript_only")
    assert ops(rig) == ["transcribe"]
    detail = views.note_detail(rig.db, eid)
    assert detail["note"] is None and len(detail["segments"]) == 3 and detail["variant"] == "transcript_only"


def test_t27_consent_is_checked_right_before_sending(ready):
    rig = ready
    rig.executor.hold = True
    rig.start(external=True)
    record_event(rig)
    rig.orch.update_consent(external_summary=False)  # revoked while transcribing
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
    (eid,) = record_event(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["failed_stage"], job["error_code"]) == ("FAILED", "SUMMARIZING", "summary_evidence")
    assert rig.db.scalar("SELECT COUNT(*) FROM note") == 0
    assert views.note_detail(rig.db, eid)["note"] is None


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
    (eid,) = record_event(rig)
    detail = views.note_detail(rig.db, eid)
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
    record_event(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["variant"]) == ("COMPLETED", "transcript_only")


# ----------------------------------------------------------------------------- T-28
def test_t28_note_is_listed_once_newest_first_with_a_badge(ready):
    rig = ready
    rig.start(external=True)
    first, second = record_event(rig, 2)
    notes = views.notes_list(rig.db)
    assert [n["eid"] for n in notes] == [second, first]
    assert all(n["status"] == "ready" and n["variant"] == "full" and not n["seen"] for n in notes)
    assert rig.orch.snapshot()["unseen_notes"] == 2
    rig.orch.mark_seen(second)
    assert rig.orch.snapshot()["unseen_notes"] == 1
    assert views.notes_list(rig.db)[0]["seen"] is True


def test_t28_partial_clip_is_listed_without_a_summary(ready):
    rig = ready
    rig.start(external=True)
    rig.run(3_000)
    rig.close_eyes(2_050)
    rig.orch.session_action(None, "pause")
    notes = views.notes_list(rig.db)
    assert len(notes) == 1 and notes[0]["status"] == "partial" and notes[0]["job"] is None
    assert rig.executor.calls == []


# ----------------------------------------------------------------------------- T-34
def test_t34_503_then_success_reuses_the_single_transcript(ready):
    rig = ready
    answers = [outcome("retryable", status=503), None]
    rig.executor.summarize = lambda req: answers.pop(0) or good_note(req)
    rig.start(external=True)
    record_event(rig)
    job = rig.jobs()[0]
    assert job["phase"] == "SUMMARIZING" and job["error_code"] == "summary_server" and job["retry_at_utc"]
    rig.run(4_000)  # the first answer arrived up to 0.6 s ago
    assert ops(rig) == ["transcribe", "summarize"]  # not before the 5 s delay
    rig.run(1_200)
    assert ops(rig) == ["transcribe", "summarize", "summarize"]
    job = rig.jobs()[0]
    assert (job["phase"], job["variant"], job["error_code"]) == ("COMPLETED", "full", None)
    assert rig.db.scalar("SELECT COUNT(*) FROM segment") == 3


def test_t34_retry_delays_5_then_30_and_at_most_two_retries(ready):
    rig = ready
    rig.executor.summarize = lambda req: outcome("retryable", status=429)
    rig.start(external=True)
    record_event(rig)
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
    record_event(rig)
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
    record_event(rig)
    rig.run(120_000, step=200)
    assert ops(rig).count("summarize") == 1
    job = rig.jobs()[0]
    assert (job["phase"], job["failed_stage"], job["error_code"]) == ("FAILED", "SUMMARIZING", code)


def test_t34_consent_and_budget_are_rechecked_before_every_attempt(ready):
    rig = ready
    rig.executor.summarize = lambda req: outcome("retryable", status=503)
    rig.start(external=True)
    record_event(rig)
    rig.orch.update_consent(external_summary=False)  # revoked during the back-off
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
    record_event(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["error_code"]) == ("FAILED", "summary_budget")
    assert ops(rig) == ["transcribe"]


def test_t34_usage_is_accumulated_per_month(ready):
    rig = ready
    rig.start(external=True)
    record_event(rig)
    row = rig.db.one("SELECT * FROM usage")
    assert (row["requests"], row["input_tokens"], row["output_tokens"]) == (1, 400, 120)
    assert row["cost_usd"] == pytest.approx(400 / 1e6 * 1.0 + 120 / 1e6 * 5.0)


def test_t34_missing_key_fails_at_the_summary_stage_and_manual_retry_resumes_there(ready):
    rig = ready
    rig.secrets.clear("openai_api_key")
    rig.start(external=True)
    (eid,) = record_event(rig)
    job = rig.jobs()[0]
    assert (job["phase"], job["failed_stage"], job["error_code"]) == ("FAILED", "SUMMARIZING", "summary_auth")
    assert views.note_detail(rig.db, eid)["segments"]  # the transcript is kept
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
    record_event(rig)
    rig.run(60_000, step=200)
    job = rig.jobs()[0]
    assert job["error_code"] == "summary_response_lost" and ops(rig).count("summarize") == 1
