"""Design constants from the spec (v1.1). Thresholds are *initial design values* (PRD 5.3) —
change them only together with docs/DECISION.md and the boundary tests."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# --- Vision (FR-08, FR-11, FR-12, FR-13) -------------------------------------------------
CAMERA_WIDTH = 640
CAMERA_HEIGHT = 480
CAMERA_FPS = 15
MIN_CONFIDENCE = 0.7
MAX_FRAME_GAP_MS = 250

# Eye closure. r = EAR / personal open-eye EAR. Re-tuned 2026-12-09 from a real-face
# measurement (DECISION D-23): with a laptop camera above the screen the working gaze sits
# at r ~ 0.75, a closed eye at r ~ 0.05, so the v1.1 design values (0.55/0.60/0.65, reopen
# 0.80) kept a blink "closed" for seconds.
CLOSE_THRESHOLDS = {"low": 0.30, "standard": 0.35, "high": 0.42}  # r below -> lid closed
REOPEN_RATIO = 0.55  # r at or above -> clearly open
CLOSE_BRIDGE_MS = 150  # a closure survives shorter non-closed flickers; longer ones end it
BLINK_IGNORE_MS = 200
SUSPECT_MS = 800

# What is confirmed (DECISION DEC-054, 2026-12-30 — the user: "too sensitive ... eyes closed,
# hardly moving, the head dropped ... alert when that has gone on for a minute or more").
# Before that a closure of 2.0 s was confirmed, or three closures with a nod within 10 s, or
# 30 s with the head down. Now there is one rule: the signs of sleep — eyes not seen open,
# hands off the PC, the head not turning — add up to this much observed time.
SLEEP_CONFIRM_MS = 60_000  # the user's number
# A stretch survives this long without a frame that shows the signs (the face drops out
# at steep angles; measured D-25, where it was HEAD_DOWN_GAP_MS). The break itself is not
# counted as sleep.
SLEEP_GAP_MS = 2000
# Eyes clearly open for longer than this end the stretch. The same length that the awake
# hold forgives as a blink the other way round (BLINK_IGNORE_MS): one noisy frame does
# not wake a sleeper, a glance up does.
SLEEP_OPEN_BREAK_MS = 200
# Turning the head sideways by this much within the window is movement, not sleep. Neither
# number comes from a real-face measurement; they are set far above what a still head reads.
SLEEP_TURN_DEG = 15.0
SLEEP_TURN_WINDOW_MS = 2000

# When the lids cannot be observed (D-24). Looking down at the keyboard or desk hides the
# eye from a camera above the screen: EAR is the same as with closed eyes.
HEAD_LOW_DEG = 8.0  # head this far below the recent open-eye pose -> lids not observable
OPEN_POSE_WINDOW_MS = 60_000  # the open-eye pose follows posture over this window
OPEN_POSE_PERCENTILE = 0.90
# How long the most lowered open-eye pose is remembered as "the screen pose" while the head
# is raised (watching the teacher). It comes from the session itself, not from the stored
# calibration, so a moved laptop or camera cannot pin it (DECISION DEC-044).
OPEN_POSE_MEMORY_MS = 10 * 60_000
OPEN_POSE_SAMPLE_MS = 200
INPUT_ACTIVE_MS = 3000  # keyboard / mouse used this recently -> the user is working, not dozing
INPUT_AWAKE_MS = 3000  # continuous input for this long during an alert counts as awake
INPUT_CONTINUOUS_MS = 1000
TURNED_YAW_DEG = 40.0  # face turned further than this -> eyes not judged, but not "absent"
# Head down with closed-looking lids and no input (D-25): writing or reading on the desk
# looks the same to the camera. It counts toward the minute above like closed eyes do, and
# a glance up or a key press ends it. After the user answers "false alarm" to an alert that
# was mostly head-down, the posture alone is not counted for this long.
HEAD_DOWN_MUTE_MS = 10 * 60_000

UNRECOGNIZED_MS = 2000
AWAY_MS = 15_000

# Detection check window (DECISION DEC-043): a dry run outside a session closes the camera
# by itself after this long, so a forgotten window does not keep it on.
CHECK_MAX_MS = 10 * 60_000

# --- Calibration (FR-10) -----------------------------------------------------------------
CALIB_OPEN_MS = 15_000
CALIB_BLINK_MS = 5_000
CALIB_MIN_VALID_RATIO = 0.80

# --- Alerts (FR-18..FR-21) ---------------------------------------------------------------
STAGE_MOBILE_2_MS = 10_000
STAGE_PC_MS = 20_000
NO_RESPONSE_MS = 60_000
COOLDOWN_MS = 60_000
AWAKE_HOLD_MS = 3000
PUSH_TTL_S = 30
PUSH_TIMEOUT_S = 5.0

# --- Expression LCD (DECISION DEC-046) ---------------------------------------------------
# An optional USB display (Waveshare ESP32-S3-LCD-1.47B) that shows one bit: a drowsiness
# event is open, or not. These IDs are the ESP32-S3's built-in USB serial, which every board
# with that chip shares, so a port is used only after the firmware has named itself.
LCD_USB_IDS = ((0x303A, 0x1001),)
LCD_BAUD = 115200
LCD_ID_PREFIX = "REFOCUS-LCD "
LCD_HELLO_TRIES = 3  # a board that is still booting misses the first question
LCD_READ_TIMEOUT_S = 0.5
LCD_WRITE_TIMEOUT_S = 0.5
LCD_RESCAN_S = 3.0  # how often an absent display is looked for
LCD_POLL_S = 0.5
# The state is repeated this often. The firmware drops an alert it has not heard about for
# 10 s (HOST_TIMEOUT_MS in firmware/src/main.cpp), so a dead backend cannot leave it on.
LCD_KEEPALIVE_S = 2.0
# The eyes the firmware can draw (DEC-050), and the values of the setting lcd_design. The
# position is the protocol: the first is sent as b"q", the next as b"r", and so on, and the
# firmware numbers its designs the same way. New designs go at the end.
LCD_DESIGNS = ("round", "pupil", "pixel", "cat", "ring")
DEFAULT_LCD_DESIGN = "round"

# The LCD's two eyes follow the user's two eyes separately, in three steps each: shut,
# narrowed, as usual (DEC-049). The fourth step, wide, was taken out at the user's request
# (DEC-052): an eye opened wider than usual is drawn as usual. Display only — none of this
# takes part in the drowsiness judgement. An eye counts as shut below the same threshold the
# judgement uses; how far an open eye is open is compared with how open that eye has usually
# been in this session. The step limits below were chosen without a real-face measurement
# (`scripts/diagnose_eyes.py --eyes` takes one).
EYE_REF_WINDOW_MS = 60_000  # "usually" = the median over this long
EYE_REF_SAMPLE_MS = 200
EYE_REF_MIN_SAMPLES = 10  # until then an open eye is drawn as usual, never narrowed
EYE_NARROW_BELOW = 0.70  # x the eye's usual opening: drawn narrowed below this ...
EYE_NARROW_UNTIL = 0.78  # ... until it is back above this
EYE_SMOOTH_FRAMES = 3  # the open steps use the median of this many frames; shutting is immediate
WINK_MAX_YAW_DEG = 20.0  # one eye shut is drawn as a wink only with the face toward the camera

# --- Audio (FR-09, FR-22..FR-24 as changed by DECISION DEC-048) ---------------------------
# A session with recording permission is recorded whole, to one file. The 5 / 10 / 15 minute
# RAM ring of v1.1 and its setting are gone.
SAMPLE_RATE = 16_000
MIC_STALL_MS = 1500
MIC_REOPEN_EVERY_MS = 2000

# --- Recovery jobs (FR-25..FR-27, FR-34) -------------------------------------------------
MAX_PENDING_JOBS = 3
RETRY_DELAYS_S = (5, 30)  # used when the response has no Retry-After
MAX_AUTO_RETRIES = 2
UNCERTAIN_LOGPROB = -1.0
STT_MODEL = "small"
STT_LANGUAGE = "ko"
DEFAULT_SUMMARY_MODEL = "gpt-6.1-terra"
# USD per 1M tokens (PRD 21). Re-check provider pricing before release.
PRICE_INPUT_PER_M = 1.0
PRICE_OUTPUT_PER_M = 5.0
DEFAULT_MONTHLY_BUDGET_USD = 3.0
ESTIMATED_REQUEST_USD = 0.009  # the least a request is counted as; a whole lecture is estimated from its size
# One request now carries a whole lecture (DEC-048): a longer answer and more time to write it.
# Neither figure has been tried against the real service (no call has ever been made, DEC-019).
SUMMARY_MAX_OUTPUT_TOKENS = 6000
SUMMARY_TIMEOUT_S = 180.0

# --- Storage (FR-33) ---------------------------------------------------------------------
MIN_FREE_BYTES = 500 * 1024 * 1024
QUOTA_BYTES = 2 * 1024 * 1024 * 1024
RETENTION_CHOICES = (1, 7, 30)
DEFAULT_RETENTION_DAYS = 7

# --- Process -----------------------------------------------------------------------------
HEARTBEAT_S = 2.0
TICK_S = 0.05
PREVIEW_FPS = 10
# On-screen camera image for the calibration screen and the detection check window
# (DECISION DEC-008, changed 2026-12-10). Display only: never written, logged or sent out.
PREVIEW_IMAGE_WIDTH = 480
PREVIEW_JPEG_QUALITY = 70
AUTH_HEADER = "x-refocus-token"


@dataclass(frozen=True)
class Paths:
    data_dir: Path
    model_dir: Path

    @property
    def db(self) -> Path:
        return self.data_dir / "refocus.db"

    @property
    def clips(self) -> Path:
        return self.data_dir / "clips"

    @property
    def logs(self) -> Path:
        return self.data_dir / "logs"

    @property
    def face_model(self) -> Path:
        return self.model_dir / "face_landmarker.task"

    @property
    def stt_model(self) -> Path:
        return self.model_dir / f"faster-whisper-{STT_MODEL}"

    def ensure(self) -> None:
        for p in (self.data_dir, self.clips, self.logs):
            p.mkdir(parents=True, exist_ok=True)


def default_model_dir() -> Path:
    env = os.environ.get("REFOCUS_MODEL_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / "models"


def build_mode() -> str:
    """'dev' enables FR-36 simulation routes. Anything else is a release build."""
    return "dev" if os.environ.get("REFOCUS_BUILD") == "dev" else "release"
