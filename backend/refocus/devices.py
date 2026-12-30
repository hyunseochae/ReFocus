"""Real capture devices: webcam (OpenCV + MediaPipe Face Landmarker) and microphone
(sounddevice). Frames are turned into features and discarded — no image is ever written
to disk, logged or sent off this PC. While the calibration screen or the detection check
window is open, a small copy of the frame goes to that screen for display and nowhere else
(DECISION DEC-008). Audio goes to the RAM ring only.
"""

from __future__ import annotations

import base64
import logging
import math
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from . import config
from .clock import Clock
from .detection import Frame, eye_aspect_ratio
from .sources import DeviceError, Post

log = logging.getLogger("refocus.devices")

# MediaPipe face-mesh indices. EAR points per eye: corners (w) and two lid pairs (v1, v2).
_EYE_A = {"corners": (33, 133), "lids": ((160, 144), (158, 153))}
_EYE_B = {"corners": (362, 263), "lids": ((385, 380), (387, 373))}
# Contours for the landmark-only preview (S02/S03).
_EYE_A_RING = [33, 7, 163, 144, 145, 153, 154, 155, 133, 173, 157, 158, 159, 160, 161, 246]
_EYE_B_RING = [362, 382, 381, 380, 374, 373, 390, 249, 263, 466, 388, 387, 386, 385, 384, 398]
_OVAL = [10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377, 152, 148,
         176, 149, 150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109]
_LIPS = [61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 409, 270, 269, 267, 0, 37, 39, 40, 185]
_BROWS = [70, 63, 105, 66, 107, 336, 296, 334, 293, 300]
_NOSE = [168, 6, 197, 195, 5, 4, 1]
_PREVIEW_ORDER = _EYE_A_RING + _EYE_B_RING + _OVAL + _LIPS + _BROWS + _NOSE
_PREVIEW_EYES = [[0, len(_EYE_A_RING)], [len(_EYE_A_RING), len(_EYE_A_RING) + len(_EYE_B_RING)]]

OCCLUSION_EAR_RATIO = 0.5  # one eye far smaller than the other -> treated as hidden


def _dist(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.hypot(a[0] - b[0], a[1] - b[1]))


def _eye_ear(pts: np.ndarray, spec: dict) -> float | None:
    c0, c1 = spec["corners"]
    (u1, l1), (u2, l2) = spec["lids"]
    return eye_aspect_ratio(_dist(pts[c0], pts[c1]), _dist(pts[u1], pts[l1]), _dist(pts[u2], pts[l2]))


def head_angles(matrix: np.ndarray) -> tuple[float, float]:
    """(pitch_down_deg, yaw_deg) from the facial transformation matrix.

    Camera space is right-handed with +Y up and the face looking toward +Z, so a face
    tilting down has a normal whose Y component turns negative.
    """
    n = matrix[:3, 2].astype(float)
    norm = float(np.linalg.norm(n)) or 1.0
    n = n / norm
    pitch_down = math.degrees(math.atan2(-n[1], n[2]))
    yaw = math.degrees(math.atan2(n[0], n[2]))
    return pitch_down, yaw


def encode_preview_image(frame_bgr: np.ndarray) -> str:
    """Camera frame -> small mirrored JPEG as a data URL, for on-screen display only.

    Mirrored like the landmark points (selfie view), so the two line up. The result is
    handed to the open calibration / check screen; it is never written to disk or logged.
    """
    import cv2

    height, width = frame_bgr.shape[:2]
    if width > config.PREVIEW_IMAGE_WIDTH:
        scaled = (config.PREVIEW_IMAGE_WIDTH, max(1, round(height * config.PREVIEW_IMAGE_WIDTH / width)))
        frame_bgr = cv2.resize(frame_bgr, scaled, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", cv2.flip(frame_bgr, 1), [cv2.IMWRITE_JPEG_QUALITY, config.PREVIEW_JPEG_QUALITY])
    if not ok:
        raise ValueError("preview image could not be encoded")
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


def largest_face(faces: list) -> int:
    """Which of the faces takes up the most of the picture: the person at the PC, not someone
    behind or beside them (DECISION DEC-055). The first one when they are the same size."""

    def area(lm: Any) -> float:
        xs = [p.x for p in lm]
        ys = [p.y for p in lm]
        return (max(xs) - min(xs)) * (max(ys) - min(ys))

    return max(range(len(faces)), key=lambda i: area(faces[i]))


def features_from_result(result: Any, t_ms: int, width: int, height: int) -> tuple[Frame, dict]:
    """Landmarker result -> (Frame, preview). The image itself is not used past this point.

    With several faces in the picture the biggest one is judged and the others are left
    alone (DEC-055, the user's request). v1.1 threw such a frame away, which stopped all
    judgement for as long as anyone else could be seen — in a lecture room, always."""
    faces = result.face_landmarks or []
    empty = {"valid": False, "reason": "no_face", "points": [], "eyes": _PREVIEW_EYES, "r": None, "ear": None, "pitch_deg": None, "yaw_deg": None}
    if len(faces) == 0:
        return Frame.invalid(t_ms, "no_face"), empty
    which = largest_face(faces) if len(faces) > 1 else 0
    lm = faces[which]
    pts = np.array([[p.x * width, p.y * height] for p in lm], dtype=np.float64)
    points: list[float] = []
    for idx in _PREVIEW_ORDER:
        points.append(round(1.0 - float(lm[idx].x), 4))  # mirrored for a selfie view
        points.append(round(float(lm[idx].y), 4))
    preview = {"valid": True, "reason": None, "points": points, "eyes": _PREVIEW_EYES, "r": None, "ear": None, "pitch_deg": None, "yaw_deg": None}

    # In the face mesh the points of _EYE_A lie on the person's own right eye (left in an
    # unmirrored picture) and those of _EYE_B on the person's own left eye.
    ear_a, ear_b = _eye_ear(pts, _EYE_A), _eye_ear(pts, _EYE_B)
    if ear_a is None or ear_b is None:
        return Frame.invalid(t_ms, "eye_width_zero"), {**preview, "valid": False, "reason": "occluded"}
    matrices = result.facial_transformation_matrixes or []
    if len(matrices) <= which:
        return Frame.invalid(t_ms, "low_confidence"), {**preview, "valid": False, "reason": "low_confidence"}
    pitch, yaw = head_angles(np.asarray(matrices[which]))  # the same face's own pose
    preview["pitch_deg"] = round(pitch, 1)
    preview["yaw_deg"] = round(yaw, 1)
    if abs(yaw) > config.TURNED_YAW_DEG:
        # Looking far to the side (e.g. at a teacher): the far eye is hidden. The face is
        # there, so this is "not judged", never "absent".
        return Frame.invalid(t_ms, "turned"), {**preview, "valid": False, "reason": "occluded"}
    hi, lo = max(ear_a, ear_b), min(ear_a, ear_b)
    if hi > 0.15 and lo / hi < OCCLUSION_EAR_RATIO:
        # For the judgement one eye is hidden and the frame does not count. The two readings
        # still travel with it: a wink reads exactly like this, and the expression LCD may
        # draw one (DEC-049). Nothing else uses them.
        hidden = Frame(
            t_ms=t_ms, valid=False, invalid_reason="occluded",
            ear_left=ear_b, ear_right=ear_a, pitch_deg=pitch, yaw_deg=yaw,
        )
        return hidden, {**preview, "valid": False, "reason": "occluded"}
    ear = (ear_a + ear_b) / 2.0
    preview["ear"] = round(ear, 4)
    return Frame(t_ms=t_ms, valid=True, ear=ear, ear_left=ear_b, ear_right=ear_a, pitch_deg=pitch, yaw_deg=yaw), preview


class OpenCvCamera:
    """640x480 @ 15 fps target. A reader thread keeps only the newest frame; the processor
    thread extracts features from it and drops the pixels."""

    def __init__(self, model_path: Path, clock: Clock) -> None:
        # Set by the orchestrator while a screen that shows the camera is open (calibration,
        # detection check). Only then does a preview carry an image.
        self.preview_image = False
        self._model_path = model_path
        self._clock = clock
        self.name: str | None = None
        self._cap: Any = None
        self._landmarker: Any = None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._latest: tuple[Any, int] | None = None
        self._cond = threading.Condition()
        self._open = False

    def device_key(self, device_id: str | None) -> str:
        return f"cam:{device_id or '0'}"

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self, device_id: str | None, post: Post, gen: int) -> None:
        import cv2

        self.close()
        if not self._model_path.is_file():
            raise DeviceError("no_device")
        index = int(device_id) if (device_id and device_id.isdigit()) else 0
        cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            raise DeviceError("no_device")
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, config.CAMERA_WIDTH)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, config.CAMERA_HEIGHT)
        cap.set(cv2.CAP_PROP_FPS, config.CAMERA_FPS)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        # Opening and reading are verified separately (FR-08).
        first = None
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            ok, frame = cap.read()
            if ok and frame is not None:
                first = frame
                break
            time.sleep(0.05)
        if first is None:
            cap.release()
            raise DeviceError("busy")
        del first
        try:
            self._landmarker = self._create_landmarker()
        except Exception as exc:
            cap.release()
            log.error("face landmarker unavailable: %s", type(exc).__name__)
            raise DeviceError("no_device")
        self._cap = cap
        self.name = camera_name(index)
        self._stop = threading.Event()
        self._latest = None
        self._open = True
        stop = self._stop
        self._threads = [
            threading.Thread(target=self._read_loop, args=(cap, stop, post, gen), name="refocus-cam-read", daemon=True),
            threading.Thread(target=self._process_loop, args=(stop, post, gen), name="refocus-cam-proc", daemon=True),
        ]
        for t in self._threads:
            t.start()

    def _create_landmarker(self) -> Any:
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision

        options = vision.FaceLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_path=str(self._model_path)),
            running_mode=vision.RunningMode.VIDEO,
            num_faces=2,  # a second face is found so that the bigger of the two can be chosen (DEC-055)
            min_face_detection_confidence=config.MIN_CONFIDENCE,
            min_face_presence_confidence=config.MIN_CONFIDENCE,
            min_tracking_confidence=config.MIN_CONFIDENCE,
            output_facial_transformation_matrixes=True,
        )
        return vision.FaceLandmarker.create_from_options(options)

    def _read_loop(self, cap: Any, stop: threading.Event, post: Post, gen: int) -> None:
        failures = 0
        min_interval = 1.0 / (config.CAMERA_FPS * 1.5)
        last = 0.0
        while not stop.is_set():
            ok, frame = cap.read()
            if not ok or frame is None:
                failures += 1
                if failures >= 20:  # ~1 s of failed reads = the device is gone
                    self._open = False
                    post(("cam_error", gen, "read_failed"))
                    break
                time.sleep(0.05)
                continue
            failures = 0
            now = time.monotonic()
            if now - last < min_interval:
                continue  # the driver delivers faster than the target: skip
            last = now
            with self._cond:
                self._latest = (frame, self._clock.now_ms())  # older unprocessed frame is dropped
                self._cond.notify()
        with self._cond:
            self._latest = None
            self._cond.notify_all()

    def _process_loop(self, stop: threading.Event, post: Post, gen: int) -> None:
        import cv2
        import mediapipe as mp

        landmarker = self._landmarker
        origin = self._clock.now_ms()
        last_ts = -1
        while not stop.is_set():
            with self._cond:
                if self._latest is None:
                    self._cond.wait(0.2)
                item, self._latest = self._latest, None
            if item is None:
                continue
            frame, t_ms = item
            try:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                height, width = rgb.shape[:2]
                ts = max(last_ts + 1, t_ms - origin)
                last_ts = ts
                result = landmarker.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), ts)
                features, preview = features_from_result(result, t_ms, width, height)
                if self.preview_image:
                    preview["image"] = encode_preview_image(frame)
            except Exception as exc:
                log.warning("frame skipped: %s", type(exc).__name__)
                features, preview = Frame.invalid(t_ms, "low_confidence"), None
            finally:
                del frame, item  # pixels are discarded here
            post(("frame", gen, features, preview))

    def close(self) -> None:
        self._open = False
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        for t in self._threads:
            t.join(2.0)
        self._threads = []
        if self._cap is not None:
            try:
                self._cap.release()
            finally:
                self._cap = None
        if self._landmarker is not None:
            try:
                self._landmarker.close()
            except Exception:
                pass
            self._landmarker = None


# ---------------------------------------------------------------------------- microphone
class SoundDeviceMic:
    """Negotiates the input format, normalises to 16 kHz mono PCM16 and posts 100 ms blocks.
    The PortAudio callback only enqueues. A stalled stream is reported as lost (a gap), and
    the device is reopened in the background; audio then starts a new continuous segment."""

    BLOCK_MS = 100

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self.name: str | None = None
        self._stream: Any = None
        self._raw: "queue.Queue[tuple]" = queue.Queue(maxsize=600)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._open = False
        self._native_rate = config.SAMPLE_RATE
        self._resampler: Any = None

    @property
    def is_open(self) -> bool:
        return self._open

    def _resolve(self, device_id: str | None) -> int | None:
        import sounddevice as sd

        if device_id:
            for info in input_devices():
                if info["id"] == device_id:
                    return info["index"]
        try:
            default = sd.default.device[0]
            return default if default is not None and default >= 0 else None
        except Exception:
            return None

    def _start_stream(self, index: int | None) -> None:
        import sounddevice as sd

        def callback(indata, frames, _time, status) -> None:  # PortAudio thread: enqueue only
            try:
                self._raw.put_nowait((indata.copy(), bool(status.input_overflow), self._clock.now_ms()))
            except queue.Full:
                pass

        info = sd.query_devices(index, "input") if index is not None else sd.query_devices(kind="input")
        self.name = str(info["name"])
        hostapi = sd.query_hostapis(info["hostapi"])["name"]
        attempts: list[tuple[int, Any]] = []
        if "WASAPI" in hostapi:
            attempts.append((config.SAMPLE_RATE, sd.WasapiSettings(auto_convert=True)))
        attempts.append((config.SAMPLE_RATE, None))
        attempts.append((int(info["default_samplerate"]), None))
        last_exc: Exception | None = None
        for rate, extra in attempts:
            try:
                stream = sd.InputStream(
                    samplerate=rate,
                    channels=1,
                    dtype="int16",
                    device=index,
                    blocksize=rate * self.BLOCK_MS // 1000,
                    callback=callback,
                    extra_settings=extra,
                )
                stream.start()
            except Exception as exc:  # PortAudioError and friends
                last_exc = exc
                continue
            self._stream = stream
            self._native_rate = rate
            self._resampler = None
            if rate != config.SAMPLE_RATE:
                import soxr

                self._resampler = soxr.ResampleStream(rate, config.SAMPLE_RATE, 1, dtype="int16")
            return
        raise last_exc or RuntimeError("no input format")

    def open(self, device_id: str | None, post: Post, gen: int) -> None:
        self.close()
        index = self._resolve(device_id)
        try:
            self._start_stream(index)
        except Exception as exc:
            text = str(exc).lower()
            log.warning("mic open failed: %s", type(exc).__name__)
            raise DeviceError("no_device" if ("no" in text and "device" in text) or index is None else "format")
        self._stop = threading.Event()
        self._open = True
        self._thread = threading.Thread(
            target=self._consume, args=(self._stop, post, gen, index), name="refocus-mic", daemon=True
        )
        self._thread.start()

    def _close_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.abort()
                stream.close()
            except Exception:
                pass

    def _consume(self, stop: threading.Event, post: Post, gen: int, index: int | None) -> None:
        started = False
        first_ms = 0
        delivered = 0  # 16 kHz samples posted in this continuous segment
        gap_ms_total = 0
        last_block = time.monotonic()
        lost = False
        while not stop.is_set():
            try:
                data, overflow, t_ms = self._raw.get(timeout=0.2)
            except queue.Empty:
                stalled_ms = (time.monotonic() - last_block) * 1000
                if not lost and stalled_ms > config.MIC_STALL_MS:
                    lost = True
                    started = False
                    post(("mic_lost", gen))
                    self._close_stream()
                if lost and stalled_ms > config.MIC_REOPEN_EVERY_MS:
                    last_block = time.monotonic()
                    try:
                        self._start_stream(index)
                        lost = False
                    except Exception:
                        pass
                continue
            last_block = time.monotonic()
            mono = data.reshape(-1)
            if self._resampler is not None:
                mono = self._resampler.resample_chunk(mono)
                if mono.size == 0:
                    continue
            pcm = np.ascontiguousarray(mono, dtype=np.int16)
            block_ms = pcm.size * 1000 // config.SAMPLE_RATE
            if not started:
                started = True
                first_ms = t_ms - block_ms
                delivered = 0
                gap_ms_total = 0
                post(("audio_start", gen, first_ms))
            elif overflow:
                # Overrun: the hole is measured on the monotonic clock and kept as a gap.
                expected_ms = (t_ms - first_ms) - gap_ms_total
                missing = expected_ms - (delivered * 1000 // config.SAMPLE_RATE) - block_ms
                if missing >= 20:
                    gap_ms_total += missing
                    post(("audio_gap", gen, int(missing)))
            delivered += int(pcm.size)
            post(("audio", gen, pcm))

    def close(self) -> None:
        self._open = False
        self._stop.set()
        if self._thread is not None:
            self._thread.join(2.0)
            self._thread = None
        self._close_stream()
        while True:
            try:
                self._raw.get_nowait()
            except queue.Empty:
                break


# ---------------------------------------------------------------------------- toolkit
_camera_names: list[str] = []
_camera_names_at = 0.0
_camera_names_lock = threading.Lock()
_camera_refresh: threading.Thread | None = None


def _query_camera_names() -> list[str]:
    try:
        out = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                "Get-CimInstance Win32_PnPEntity -Filter \"PNPClass='Camera' OR PNPClass='Image'\""
                " | Where-Object { $_.Status -eq 'OK' } | ForEach-Object { $_.Name }",
            ],
            capture_output=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return [line.strip() for line in out.stdout.decode("utf-8", "replace").splitlines() if line.strip()]
    except Exception:
        return []


def refresh_camera_names(wait_s: float = 0.0) -> list[str]:
    """Device names come from a slow OS query, so it runs in the background and is cached.
    Opening the camera never waits for it."""
    global _camera_refresh, _camera_names, _camera_names_at

    def work() -> None:
        global _camera_names, _camera_names_at
        names = _query_camera_names()
        with _camera_names_lock:
            if names or not _camera_names:
                _camera_names = names
            _camera_names_at = time.monotonic()

    with _camera_names_lock:
        stale = time.monotonic() - _camera_names_at > 30
        running = _camera_refresh is not None and _camera_refresh.is_alive()
        if stale and not running:
            _camera_refresh = threading.Thread(target=work, name="refocus-cam-names", daemon=True)
            _camera_refresh.start()
        thread = _camera_refresh
    if wait_s > 0 and thread is not None:
        thread.join(wait_s)
    with _camera_names_lock:
        return list(_camera_names)


def camera_name(index: int) -> str:
    names = refresh_camera_names()
    return names[index] if 0 <= index < len(names) else f"카메라 {index + 1}"


def input_devices() -> list[dict]:
    import sounddevice as sd

    devices = sd.query_devices()
    hostapis = sd.query_hostapis()
    wasapi = next((i for i, h in enumerate(hostapis) if "WASAPI" in h["name"]), None)
    try:
        default_index = sd.default.device[0]
    except Exception:
        default_index = -1
    default_name = devices[default_index]["name"] if default_index is not None and 0 <= default_index < len(devices) else ""
    out: list[dict] = []
    for i, d in enumerate(devices):
        if d["max_input_channels"] < 1:
            continue
        if wasapi is not None and d["hostapi"] != wasapi:
            continue  # one host API only: otherwise every device is listed several times
        name = str(d["name"])
        out.append({"id": name, "name": name, "index": i, "is_default": bool(default_name) and name.startswith(default_name[:28])})
    return out


class DeviceToolkit:
    """Listing and one-shot probes for S02. Probes record nothing."""

    def __init__(self, model_path: Path) -> None:
        self._model_path = model_path
        refresh_camera_names()  # warm the cache at startup

    def list_devices(self) -> dict:
        cameras = [{"id": str(i), "name": n, "is_default": i == 0} for i, n in enumerate(refresh_camera_names(wait_s=12.0))]
        try:
            mics = [{"id": d["id"], "name": d["name"], "is_default": d["is_default"]} for d in input_devices()]
        except Exception:
            mics = []
        return {"cameras": cameras, "mics": mics}

    def probe_camera(self, device_id: str | None) -> dict:
        import cv2

        index = int(device_id) if (device_id and str(device_id).isdigit()) else 0
        result = {"ok": False, "name": None, "opened": False, "first_frame": False,
                  "width": None, "height": None, "fps": None, "error": None}
        cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        try:
            if not cap.isOpened():
                result["error"] = "no_device"
                return result
            result["opened"] = True
            result["name"] = camera_name(index)
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, config.CAMERA_WIDTH)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, config.CAMERA_HEIGHT)
            cap.set(cv2.CAP_PROP_FPS, config.CAMERA_FPS)
            deadline = time.monotonic() + 4.0
            frame = None
            while time.monotonic() < deadline:
                ok, frame = cap.read()
                if ok and frame is not None:
                    break
                frame = None
                time.sleep(0.05)
            if frame is None:
                result["error"] = "busy"
                return result
            result["first_frame"] = True
            result["height"], result["width"] = int(frame.shape[0]), int(frame.shape[1])
            del frame
            count, t0 = 0, time.monotonic()
            while time.monotonic() - t0 < 1.0:
                ok, frame = cap.read()
                if ok:
                    count += 1
                del frame
            result["fps"] = round(count / max(0.001, time.monotonic() - t0), 1)
            result["ok"] = True
            return result
        finally:
            cap.release()

    def probe_mic(self, device_id: str | None) -> dict:
        import sounddevice as sd

        result = {"ok": False, "name": None, "native_rate": None, "peak_dbfs": None, "error": None}
        index = None
        try:
            if device_id:
                index = next((d["index"] for d in input_devices() if d["id"] == device_id), None)
            info = sd.query_devices(index, "input") if index is not None else sd.query_devices(kind="input")
        except Exception:
            result["error"] = "no_device"
            return result
        result["name"] = str(info["name"])
        result["native_rate"] = int(info["default_samplerate"])
        try:
            rate = int(info["default_samplerate"])
            data = sd.rec(int(rate * 1.2), samplerate=rate, channels=1, dtype="int16", device=index)
            sd.wait()
        except Exception as exc:
            result["error"] = "busy" if "busy" in str(exc).lower() or "use" in str(exc).lower() else "format"
            return result
        peak = int(np.max(np.abs(data.astype(np.int32)))) if data.size else 0
        del data  # level only; nothing is kept
        result["peak_dbfs"] = round(20 * math.log10(max(peak, 1) / 32768.0), 1)
        result["ok"] = True
        return result
