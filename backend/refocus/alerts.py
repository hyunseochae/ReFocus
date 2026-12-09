"""Staged arousal support (FR-15..FR-21): pure stage planner + Pushover adapter.

Monotonic schedule from the confirmation: +0 s mobile, +10 s mobile again if drowsiness
persists, +20 s PC alert if it still persists, +60 s give up and recommend a break.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Callable

import httpx

from . import config

log = logging.getLogger("refocus.alerts")

STAGES = ("mobile_1", "mobile_2", "pc")
_DUE_MS = {"mobile_1": 0, "mobile_2": config.STAGE_MOBILE_2_MS, "pc": config.STAGE_PC_MS}
_RANK = {"mobile_1": 0, "mobile_2": 1, "pc": 2}


class AlertPlan:
    """Decides which stage runs now. Each (event, stage) runs at most once.

    A stage whose time has come without valid drowsiness evidence (e.g. the face is lost)
    is held. When evidence returns, only the highest stage that is due runs; lower held
    stages are skipped. The +60 s cap is enforced by the orchestrator and is not extended.
    """

    def __init__(self, eid: str, confirmed_ms: int) -> None:
        self.eid = eid
        self.confirmed_ms = confirmed_ms
        self.status: dict[str, str] = {s: "scheduled" for s in STAGES}

    def elapsed(self, now_ms: int) -> int:
        return now_ms - self.confirmed_ms

    def timed_out(self, now_ms: int) -> bool:
        return self.elapsed(now_ms) >= config.NO_RESPONSE_MS

    def step(self, now_ms: int, evidence: bool) -> list[str]:
        """Return the stages to execute now (0 or 1 after the initial call)."""
        elapsed = self.elapsed(now_ms)
        pending_due = [s for s in STAGES if self.status[s] in ("scheduled", "held") and elapsed >= _DUE_MS[s]]
        if not pending_due:
            return []
        # The first push does not need new evidence: the confirmation itself is the evidence.
        if "mobile_1" in pending_due:
            self.status["mobile_1"] = "running"
            return ["mobile_1"]
        if not evidence:
            for s in pending_due:
                self.status[s] = "held"
            return []
        top = max(pending_due, key=lambda s: _RANK[s])
        for s in pending_due:
            self.status[s] = "running" if s == top else "skipped"
        return [top]

    def mark(self, stage: str, status: str) -> None:
        self.status[stage] = status

    def cancel_remaining(self) -> list[str]:
        cancelled = [s for s in STAGES if self.status[s] in ("scheduled", "held")]
        for s in cancelled:
            self.status[s] = "cancelled"
        return cancelled

    @property
    def pc_shown(self) -> bool:
        return self.status["pc"] == "shown"


# ---------------------------------------------------------------------------- Pushover
PUSHOVER_URL = "https://api.pushover.net/1/messages.json"
# Neutral copy only: no lecture name, timetable or inference score leaves the PC (SPEC 9.1).
ALERT_TITLE = "ReFocus"
ALERT_MESSAGE = "지금 확인이 필요해요."
ALERT_MESSAGE_REPEAT = "한 번 더 확인해 주세요."
TEST_MESSAGE = "시험 알림입니다. 기기에 표시되고 진동이 느껴지는지 확인해 주세요."


@dataclass(frozen=True)
class PushResult:
    ok: bool
    provider_status: str  # HTTP status code as text, or 'network' | 'timeout' | 'not_configured'
    request_id: str | None = None
    auth_error: bool = False


class PushClient:
    """Normal-priority push with a 30 s TTL. One attempt — an expired alert is never re-sent."""

    def __init__(
        self,
        get_keys: Callable[[], tuple[str | None, str | None]],
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._get_keys = get_keys
        self._transport = transport

    def configured(self) -> bool:
        user, token = self._get_keys()
        return bool(user and token)

    def send(self, message: str, title: str = ALERT_TITLE) -> PushResult:
        user, token = self._get_keys()
        if not user or not token:
            return PushResult(False, "not_configured")
        payload = {
            "token": token,
            "user": user,
            "title": title,
            "message": message,
            "priority": "0",
            "ttl": str(config.PUSH_TTL_S),
        }
        try:
            with httpx.Client(transport=self._transport, timeout=config.PUSH_TIMEOUT_S) as client:
                resp = client.post(PUSHOVER_URL, data=payload)
        except httpx.TimeoutException:
            return PushResult(False, "timeout")
        except httpx.HTTPError:
            return PushResult(False, "network")
        request_id = None
        errors = ""
        try:
            body = resp.json()
            request_id = body.get("request")
            errors = json.dumps(body.get("errors", ""))
            accepted = resp.status_code == 200 and body.get("status") == 1
        except ValueError:
            accepted = False
        if accepted:
            # Acceptance proves the request only — not delivery, display or vibration (FR-17).
            return PushResult(True, "200", request_id)
        auth = resp.status_code in (400, 401, 403) and ("token" in errors or "user" in errors)
        log.warning("push request rejected status=%s auth=%s", resp.status_code, auth)
        return PushResult(False, str(resp.status_code), request_id, auth_error=auth)


class StubPushClient:
    """Dev-build stand-in (FR-36). Produces no real-device evidence."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.next_result: PushResult | None = None

    def configured(self) -> bool:
        return True

    def send(self, message: str, title: str = ALERT_TITLE) -> PushResult:
        self.sent.append(message)
        if self.next_result is not None:
            result, self.next_result = self.next_result, None
            return result
        return PushResult(True, "200", f"stub-{len(self.sent):04d}")
