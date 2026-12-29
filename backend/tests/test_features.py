"""Unit — camera result -> features (FR-13, DEC-049). No camera, no MediaPipe: a hand-made
landmark list stands in for the face landmarker's answer."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from refocus.devices import _EYE_A, _EYE_B, features_from_result

W, H = 640, 480
EYE_PX = 40.0  # corner to corner


def face(person_right: float, person_left: float, yaw_deg: float = 0.0) -> SimpleNamespace:
    """A face whose two eyes have the given EAR. In an unmirrored picture the person's right
    eye is on the left."""
    pts = [SimpleNamespace(x=0.5, y=0.5) for _ in range(478)]

    def place(spec: dict, x_px: float, ear: float) -> None:
        y = 200.0
        half = ear * EYE_PX / 2.0  # both lid pairs the same height: EAR = height / width
        c0, c1 = spec["corners"]
        pts[c0] = SimpleNamespace(x=x_px / W, y=y / H)
        pts[c1] = SimpleNamespace(x=(x_px + EYE_PX) / W, y=y / H)
        for i, (upper, lower) in enumerate(spec["lids"]):
            x = (x_px + EYE_PX * (0.35 + 0.3 * i)) / W
            pts[upper] = SimpleNamespace(x=x, y=(y - half) / H)
            pts[lower] = SimpleNamespace(x=x, y=(y + half) / H)

    place(_EYE_A, 220.0, person_right)
    place(_EYE_B, 380.0, person_left)
    turn = np.radians(yaw_deg)
    matrix = np.eye(4)
    matrix[:3, 2] = [np.sin(turn), 0.0, np.cos(turn)]  # the face's forward direction
    return SimpleNamespace(face_landmarks=[pts], facial_transformation_matrixes=[matrix])


def test_each_eye_travels_with_the_frame_as_the_persons_own_left_and_right():
    frame, _ = features_from_result(face(person_right=0.30, person_left=0.24), 100, W, H)
    assert frame.valid and frame.ear == pytest.approx(0.27)
    assert (frame.ear_left, frame.ear_right) == (pytest.approx(0.24), pytest.approx(0.30))


def test_one_eye_far_smaller_is_hidden_for_the_judgement_but_keeps_both_readings():
    frame, preview = features_from_result(face(person_right=0.28, person_left=0.03), 100, W, H)
    assert not frame.valid and frame.invalid_reason == "occluded" and frame.ear is None
    assert (frame.ear_left, frame.ear_right) == (pytest.approx(0.03), pytest.approx(0.28))
    assert frame.yaw_deg == pytest.approx(0.0) and frame.pitch_deg == pytest.approx(0.0)
    assert preview["valid"] is False and preview["reason"] == "occluded"


def test_a_face_turned_far_away_carries_no_readings_per_eye():
    frame, _ = features_from_result(face(0.28, 0.03, yaw_deg=45.0), 100, W, H)
    assert frame.invalid_reason == "turned" and frame.ear_left is None and frame.ear_right is None


def test_no_face_and_two_faces_carry_nothing():
    none = SimpleNamespace(face_landmarks=[], facial_transformation_matrixes=[])
    one = face(0.3, 0.3)
    two = SimpleNamespace(face_landmarks=one.face_landmarks * 2, facial_transformation_matrixes=one.facial_transformation_matrixes * 2)
    for result, reason in ((none, "no_face"), (two, "multi_face")):
        frame, _ = features_from_result(result, 100, W, H)
        assert frame.invalid_reason == reason and frame.ear_left is None
