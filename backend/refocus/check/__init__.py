"""Detection check (감지 확인 창) — everything the backend needs for it lives in this package.

The check window shows the user what the detector sees, with the same rules and the same
personal baseline, so they can tell whether it reads their face correctly. Two modes:

- dry run: outside a session. The camera is opened for the check only and a private
  Detector judges the frames. Nothing is recorded: no session, no event, no alert, no push,
  no microphone, no audio.
- session: while a real session runs, the window watches the session's own detector.

Only landmark coordinates and numbers leave the backend — never an image (same rule as the
calibration preview).
"""

from .probe import CheckProbe

__all__ = ["CheckProbe"]
