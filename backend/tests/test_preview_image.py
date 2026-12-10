"""On-screen camera image (DECISION DEC-008, changed 2026-12-10).

The calibration screen and the detection check window show the camera frame with the
landmark points drawn over it. The image exists only for display: the camera attaches it
while one of those screens is open, and never otherwise."""

from __future__ import annotations

import base64

import cv2
import numpy as np
import pytest

from refocus import config, devtools
from refocus.detection import Frame
from refocus.devices import encode_preview_image

PREFIX = "data:image/jpeg;base64,"


def decode(url: str) -> np.ndarray:
    assert url.startswith(PREFIX)
    raw = base64.b64decode(url[len(PREFIX):])
    assert raw[:3] == b"\xff\xd8\xff"  # JPEG
    return cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)


# ----------------------------------------------------------------------------- encoding
def test_the_image_is_a_small_mirrored_jpeg():
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    frame[:, :320] = 255  # the left half of the camera frame is white
    out = decode(encode_preview_image(frame))
    assert out.shape[:2] == (360, config.PREVIEW_IMAGE_WIDTH)  # downscaled, 4:3 kept
    # Mirrored like the landmark points (selfie view): white is now on the right.
    assert out[:, :200].mean() < 20 and out[:, 280:].mean() > 235


def test_a_small_frame_is_not_upscaled():
    out = decode(encode_preview_image(np.full((120, 160, 3), 128, dtype=np.uint8)))
    assert out.shape[:2] == (120, 160)


def test_the_simulated_camera_draws_its_own_clearly_synthetic_image():
    face = decode(devtools.sim_image(0.3, 0.0))
    empty = decode(devtools.sim_image(None, 0.0))
    assert face.shape[:2] == (360, config.PREVIEW_IMAGE_WIDTH)
    assert face.std() > empty.std() + 5  # a face is drawn only when there is one


# ----------------------------------------------------------------------------- when it is attached
def test_the_camera_is_asked_for_an_image_only_while_a_screen_shows_it(rig):
    cam = rig.camera
    assert cam.preview_image is False

    rig.orch.calibration_prepare()  # calibration screen open
    assert cam.preview_image is True
    rig.orch.calibration_cancel()
    assert cam.preview_image is False

    rig.orch.check_start()  # detection check window, dry run
    assert cam.preview_image is True
    rig.orch.check_stop()
    assert cam.preview_image is False

    rig.start("denied")  # a plain session: nobody is looking
    assert cam.preview_image is False
    rig.orch.check_start()  # the check window opens during the session
    assert cam.preview_image is True
    rig.orch.check_stop()  # ...and closes: the session goes on without an image
    assert cam.preview_image is False and rig.phase == "MONITORING"


def test_a_session_started_from_a_dry_run_keeps_the_image_for_the_open_window(rig):
    rig.orch.check_start()
    rig.start("denied")
    assert rig.phase == "MONITORING" and rig.camera.preview_image is True
    rig.orch.session_action(None, "stop")
    rig.orch.check_stop()
    assert rig.camera.preview_image is False


def test_a_failed_camera_open_leaves_no_image_request_behind(rig):
    rig.camera.fail_with = "busy"
    with pytest.raises(Exception):
        rig.orch.check_start()
    assert rig.camera.preview_image is False and rig.orch.check.watching is False


def test_the_image_reaches_the_window_and_nothing_else(rig):
    seen: list[dict] = []
    rig.orch.add_listener(lambda kind, payload: seen.append(payload) if kind == "preview" else None)
    image = encode_preview_image(np.full((480, 640, 3), 90, dtype=np.uint8))

    def feed(ms: int) -> None:
        for _ in range(ms // 50):
            rig.clock.advance(50)
            t = rig.clock.now_ms()
            frame = Frame(t_ms=t, valid=True, ear=0.3, pitch_deg=0.0, yaw_deg=0.0)
            preview = {"valid": True, "reason": None, "points": [0.5, 0.5], "eyes": [], "r": None, "ear": 0.3, "pitch_deg": 0.0, "yaw_deg": 0.0}
            if rig.camera.preview_image:  # what a real camera does
                preview["image"] = image
            rig.orch.on_frame(frame, preview)
            rig.orch.tick()

    rig.orch.check_start()
    feed(500)
    assert seen and all(p["image"] == image and p["check"]["mode"] == "dry_run" for p in seen)
    rig.orch.check_stop()

    # A session nobody watches: no preview is emitted at all, with or without an image.
    seen.clear()
    rig.start("denied")
    feed(500)
    assert seen == []
    rig.orch.session_action(None, "stop")

    # Nothing of it was written: no image bytes in the database or anywhere under the data folder.
    rig.db.checkpoint()
    needle = image[len(PREFIX):len(PREFIX) + 48].encode()
    for path in rig.paths.data_dir.rglob("*"):
        if path.is_file():
            assert needle not in path.read_bytes(), path.name
