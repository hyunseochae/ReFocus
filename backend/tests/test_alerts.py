"""Unit — stage planner (T-18) and the Pushover adapter."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx

from refocus.alerts import ALERT_MESSAGE, AlertPlan, PushClient


def drive(plan: AlertPlan, until_ms: int, evidence=lambda t: True, step: int = 100) -> list[tuple[int, str]]:
    ran: list[tuple[int, str]] = []
    t = 0
    while t <= until_ms:
        for stage in plan.step(plan.confirmed_ms + t, evidence(t)):
            ran.append((t, stage))
            plan.mark(stage, "shown" if stage == "pc" else "requested")
        t += step
    return ran


def test_t18_schedule_0_10_20_each_stage_once():
    plan = AlertPlan("e", 5_000)
    ran = drive(plan, 59_900)
    assert ran == [(0, "mobile_1"), (10_000, "mobile_2"), (20_000, "pc")]
    assert sum(1 for _, s in ran if s.startswith("mobile")) == 2
    assert sum(1 for _, s in ran if s == "pc") == 1


def test_t18_confirmation_at_19_9s_means_no_pc_alert():
    plan = AlertPlan("e", 0)
    ran = drive(plan, 19_900)
    cancelled = plan.cancel_remaining()  # the event closed at +19.9 s
    assert [s for _, s in ran] == ["mobile_1", "mobile_2"]
    assert cancelled == ["pc"]
    assert plan.step(20_000, True) == [] and plan.step(30_000, True) == []


def test_t18_no_evidence_holds_the_stage_then_runs_only_the_highest_due():
    plan = AlertPlan("e", 0)
    ran = drive(plan, 59_900, evidence=lambda t: t >= 22_000)  # face lost from +0 to +22 s
    assert ran == [(0, "mobile_1"), (22_000, "pc")]
    assert plan.status["mobile_2"] == "skipped"


def test_t18_held_stage_runs_when_evidence_returns_before_the_next_one():
    plan = AlertPlan("e", 0)
    ran = drive(plan, 59_900, evidence=lambda t: t >= 14_000)
    assert ran == [(0, "mobile_1"), (14_000, "mobile_2"), (20_000, "pc")]


def test_t18_never_any_stage_without_evidence_and_the_cap_is_not_extended():
    plan = AlertPlan("e", 0)
    ran = drive(plan, 59_900, evidence=lambda t: False)
    assert ran == [(0, "mobile_1")]
    assert plan.status["mobile_2"] == "held" and plan.status["pc"] == "held"
    assert not plan.timed_out(59_999) and plan.timed_out(60_000)


def _client(handler) -> PushClient:
    return PushClient(lambda: ("user-key-1234567890", "app-token-1234567890"), transport=httpx.MockTransport(handler))


def test_push_request_is_normal_priority_ttl_30_and_neutral():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
        return httpx.Response(200, json={"status": 1, "request": "req-1"})

    result = _client(handler).send(ALERT_MESSAGE)
    assert result.ok and result.provider_status == "200" and result.request_id == "req-1"
    assert seen["priority"] == "0" and seen["ttl"] == "30"
    assert set(seen) == {"token", "user", "title", "message", "priority", "ttl"}
    assert seen["message"] == ALERT_MESSAGE  # no lecture name, timetable or score


def test_push_failures_are_classified_without_retry():
    calls = []

    def bad_token(request):
        calls.append(1)
        return httpx.Response(400, json={"status": 0, "errors": ["application token is invalid"]})

    r = _client(bad_token).send("x")
    assert not r.ok and r.auth_error and r.provider_status == "400" and len(calls) == 1

    def server_error(request):
        return httpx.Response(503, text="unavailable")

    r = _client(server_error).send("x")
    assert not r.ok and not r.auth_error and r.provider_status == "503"

    def boom(request):
        raise httpx.ConnectError("offline")

    assert _client(boom).send("x").provider_status == "network"

    def slow(request):
        raise httpx.ReadTimeout("slow")

    assert _client(slow).send("x").provider_status == "timeout"


def test_push_without_keys_sends_nothing():
    def handler(request):  # pragma: no cover - must not be reached
        raise AssertionError("no request expected")

    client = PushClient(lambda: (None, None), transport=httpx.MockTransport(handler))
    assert not client.configured()
    assert client.send("x").provider_status == "not_configured"
