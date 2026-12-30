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


def test_no_face_carries_nothing():
    none = SimpleNamespace(face_landmarks=[], facial_transformation_matrixes=[])
    frame, preview = features_from_result(none, 100, W, H)
    assert frame.invalid_reason == "no_face" and frame.ear_left is None and preview["reason"] == "no_face"


def smaller(result: SimpleNamespace, scale: float, to_x: float, to_y: float) -> list:
    """The same face further from the camera: its points drawn smaller around another place."""
    return [SimpleNamespace(x=to_x + (p.x - 0.5) * scale, y=to_y + (p.y - 0.5) * scale) for p in result.face_landmarks[0]]


def together(*faces: tuple[list, np.ndarray]) -> SimpleNamespace:
    return SimpleNamespace(face_landmarks=[lm for lm, _ in faces], facial_transformation_matrixes=[m for _, m in faces])


def test_with_several_faces_the_biggest_one_is_judged():
    """DEC-055: someone behind or beside the user no longer stops the judgement. v1.1 called
    such a frame invalid ("multi_face")."""
    me = face(person_right=0.30, person_left=0.24)  # eyes open, facing the camera
    behind = face(person_right=0.03, person_left=0.03, yaw_deg=30.0)  # eyes shut, turned: a different face
    near = (me.face_landmarks[0], me.facial_transformation_matrixes[0])
    far = (smaller(behind, 0.6, 0.85, 0.2), behind.facial_transformation_matrixes[0])
    alone, _ = features_from_result(me, 100, W, H)
    for order in ((near, far), (far, near)):  # whichever the model lists first
        frame, preview = features_from_result(together(*order), 100, W, H)
        assert frame.valid and frame.invalid_reason is None
        assert (frame.ear_left, frame.ear_right) == (pytest.approx(0.24), pytest.approx(0.30))  # my eyes, not theirs
        assert frame.yaw_deg == pytest.approx(0.0)  # and my own head pose, not the other face's
        assert frame == alone  # exactly what the same face gives when it is alone
        assert preview["valid"] is True and preview["reason"] is None and preview["ear"] == pytest.approx(0.27)


def test_the_other_face_is_never_judged_even_when_mine_cannot_be():
    me = face(0.28, 0.03, yaw_deg=45.0)  # turned far away: my frame is "turned"
    behind = face(0.30, 0.30)
    result = together((me.face_landmarks[0], me.facial_transformation_matrixes[0]), (smaller(behind, 0.5, 0.8, 0.2), behind.facial_transformation_matrixes[0]))
    frame, _ = features_from_result(result, 100, W, H)
    assert frame.invalid_reason == "turned" and frame.ear is None  # not replaced by the open eyes behind me


def test_two_faces_of_the_same_size_give_the_first_and_a_missing_pose_is_no_judgement():
    one, other = face(0.30, 0.30), face(0.10, 0.10)
    twins = together((one.face_landmarks[0], one.facial_transformation_matrixes[0]), (other.face_landmarks[0], other.facial_transformation_matrixes[0]))
    assert features_from_result(twins, 100, W, H)[0].ear == pytest.approx(0.30)
    # The model gave a pose for one face only, and the bigger face is the other one.
    lone_pose = SimpleNamespace(face_landmarks=[smaller(other, 0.5, 0.8, 0.2), one.face_landmarks[0]], facial_transformation_matrixes=[other.facial_transformation_matrixes[0]])
    assert features_from_result(lone_pose, 100, W, H)[0].invalid_reason == "low_confidence"
