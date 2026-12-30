"""Guided measurement of eye / head features on a real face, for tuning detection.

A small window walks the user through a few poses (looking at the screen, looking down
with open eyes, looking toward the teacher, eyes closed …). Nothing is captured until the
user presses 시작. Only numbers derived from face landmarks are written — never an image.

  python scripts/diagnose_eyes.py <output.jsonl>
  python scripts/diagnose_eyes.py <output.jsonl> --eyes

--eyes walks through the poses the expression LCD mirrors eye by eye (DEC-049): eyes as
usual, narrowed, a wink with each eye. Each row holds both eyes' readings (`ear_a` is
the person's own right eye, `ear_b` the left), so the step limits in config.py can be set
from a real face. Wide-open eyes are no longer drawn differently (DEC-052), so there is no
pose for them.
"""

from __future__ import annotations

import json
import math
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PREP_S = 4.0
PHASES = [
    # key, what to do, seconds, eyes are closed during the phase (needs a sound cue to end)
    ("screen", "노트북 화면을 평소처럼 보세요", 7.0, False),
    ("down_open", "눈을 뜬 채로 키보드(또는 책상 위 노트)를 내려다보세요", 7.0, False),
    ("teacher_front", "화면 너머 앞쪽, 선생님·칠판이 있을 방향을 보세요", 7.0, False),
    ("teacher_side", "고개를 옆으로 돌려 선생님이 옆에 있다고 생각하고 보세요", 6.0, False),
    ("closed_front", "화면을 향한 채로 눈을 감으세요 (삐삐 소리가 날 때까지)", 7.0, True),
    ("closed_down", "조는 것처럼 고개를 떨구고 눈을 감으세요 (삐삐 소리가 날 때까지)", 7.0, True),
    ("blink", "화면을 보면서 평소처럼 자연스럽게 깜빡이세요", 7.0, False),
]

EYE_PHASES = [
    ("usual", "노트북 화면을 평소처럼 보세요", 6.0, False),
    ("narrow", "눈을 가늘게 뜨고 화면을 보세요", 5.0, False),
    ("wink_left", "왼쪽 눈만 감으세요 (오른쪽 눈은 뜬 채로, 얼굴은 화면을 향하게)", 5.0, False),
    ("wink_right", "오른쪽 눈만 감으세요 (왼쪽 눈은 뜬 채로, 얼굴은 화면을 향하게)", 5.0, False),
    ("blink", "화면을 보면서 평소처럼 자연스럽게 깜빡이세요", 5.0, False),
]

EYE_A_RING = [33, 7, 163, 144, 145, 153, 154, 155, 133, 173, 157, 158, 159, 160, 161, 246]
EYE_B_RING = [362, 382, 381, 380, 374, 373, 390, 249, 263, 466, 388, 387, 386, 385, 384, 398]
IRIS_A = [468, 469, 470, 471, 472]
IRIS_B = [473, 474, 475, 476, 477]
KEEP_POINTS = EYE_A_RING + EYE_B_RING + IRIS_A + IRIS_B
EYE_SHAPES = ("eyeBlink", "eyeLookDown", "eyeLookUp", "eyeLookIn", "eyeLookOut", "eyeSquint", "eyeWide")


def beep(times: int = 1) -> None:
    def run() -> None:
        try:
            import winsound

            for _ in range(times):
                winsound.Beep(880, 160)
                time.sleep(0.09)
        except Exception:
            pass

    threading.Thread(target=run, daemon=True).start()


def extract(result, width: int, height: int) -> dict:
    """One landmarker result -> plain numbers."""
    from refocus.devices import _EYE_A, _EYE_B, _eye_ear, head_angles
    import numpy as np

    faces = result.face_landmarks or []
    row: dict = {"faces": len(faces)}
    if len(faces) != 1:
        return row
    lm = faces[0]
    pts = np.array([[p.x * width, p.y * height] for p in lm], dtype=np.float64)
    row["ear_a"] = _eye_ear(pts, _EYE_A)
    row["ear_b"] = _eye_ear(pts, _EYE_B)
    row["eye_w_a"] = float(np.hypot(*(pts[33] - pts[133])))
    row["eye_w_b"] = float(np.hypot(*(pts[362] - pts[263])))
    row["iod_px"] = float(np.hypot(*(pts[468] - pts[473]))) if len(lm) > 473 else None
    row["face_cx"] = float(np.mean([p.x for p in lm]))
    row["face_cy"] = float(np.mean([p.y for p in lm]))
    matrices = result.facial_transformation_matrixes or []
    if matrices:
        m = np.asarray(matrices[0])
        pitch, yaw = head_angles(m)
        row["pitch"], row["yaw"] = pitch, yaw
        up = m[:3, 1] / (np.linalg.norm(m[:3, 1]) or 1.0)
        row["roll"] = math.degrees(math.atan2(up[0], up[1]))
    shapes = result.face_blendshapes or []
    if shapes:
        scores = {c.category_name: float(c.score) for c in shapes[0]}
        for name in EYE_SHAPES:
            row[f"{name}_l"] = scores.get(f"{name}Left")
            row[f"{name}_r"] = scores.get(f"{name}Right")
    if len(lm) > max(KEEP_POINTS):
        row["pts"] = [round(float(v), 5) for i in KEEP_POINTS for v in (lm[i].x, lm[i].y, lm[i].z)]
    return row


class Capture(threading.Thread):
    """Reads the camera and writes one JSON line per analysed frame while a phase is active."""

    def __init__(self, out_path: Path) -> None:
        super().__init__(daemon=True)
        self.out_path = out_path
        self.phase: str | None = None
        self.stop = threading.Event()
        self.error: str | None = None
        self.ready = threading.Event()
        self.info: dict = {}
        self.rows = 0
        self.face_ratio = 0.0
        self.live_fps = 0.0
        self.brightness = 0.0

    def _open(self, cv2):
        """Prefer 1280x720; fall back to the app's 640x480 when the camera cannot keep up.
        A camera that another program is using answers with a handful of stale frames."""
        for width, height, fourcc in ((1280, 720, "MJPG"), (640, 480, None)):
            cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap.release()
                self.error = "open"
                return None
            if fourcc:
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
            cap.set(cv2.CAP_PROP_FPS, 30)
            n, shape, t0 = 0, None, time.monotonic()
            while time.monotonic() - t0 < 2.0:
                ok, frame = cap.read()
                if ok and frame is not None:
                    n += 1
                    shape = frame.shape
                    del frame
            fps = n / 2.0
            self.info.setdefault("modes", []).append({"requested": f"{width}x{height}", "fps": round(fps, 1), "shape": shape})
            if shape is not None and fps >= 10:
                return cap
            cap.release()
        self.error = "slow"
        return None

    def run(self) -> None:
        import cv2
        import mediapipe as mp
        from collections import deque
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision

        from refocus import config

        cap = self._open(cv2)
        if cap is None:
            self.ready.set()
            return

        def make():
            return vision.FaceLandmarker.create_from_options(
                vision.FaceLandmarkerOptions(
                    base_options=mp_python.BaseOptions(model_asset_path=str(config.default_model_dir() / "face_landmarker.task")),
                    running_mode=vision.RunningMode.VIDEO,
                    num_faces=2,
                    min_face_detection_confidence=0.5,
                    min_face_presence_confidence=0.5,
                    min_tracking_confidence=0.5,
                    output_face_blendshapes=True,
                    output_facial_transformation_matrixes=True,
                )
            )

        hi, lo = make(), make()
        self.ready.set()
        t0 = time.monotonic()
        last_ts = -1
        frames = 0
        recent: deque = deque(maxlen=20)
        stamps: deque = deque(maxlen=20)
        try:
            with open(self.out_path, "w", encoding="utf-8") as out:
                while not self.stop.is_set():
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        time.sleep(0.01)
                        continue
                    frames += 1
                    phase = self.phase
                    ts = max(last_ts + 1, int((time.monotonic() - t0) * 1000))
                    last_ts = ts
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    del frame
                    self.info["width"], self.info["height"] = int(rgb.shape[1]), int(rgb.shape[0])
                    result = hi.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), ts)
                    # live check shown in the window: is exactly one face visible, and how fast?
                    recent.append(1 if len(result.face_landmarks or []) == 1 else 0)
                    stamps.append(time.monotonic())
                    self.face_ratio = sum(recent) / len(recent)
                    if len(stamps) > 1:
                        self.live_fps = (len(stamps) - 1) / max(0.001, stamps[-1] - stamps[0])
                    self.brightness = float(rgb[::8, ::8].mean())
                    if phase is not None:
                        row = extract(result, rgb.shape[1], rgb.shape[0])
                        row.update({"t": ts, "phase": phase, "res": "hi", "bright": round(self.brightness, 1)})
                        out.write(json.dumps(row) + "\n")
                        small = cv2.resize(rgb, (rgb.shape[1] // 2, rgb.shape[0] // 2), interpolation=cv2.INTER_AREA)
                        low = extract(lo.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=small), ts), small.shape[1], small.shape[0])
                        low.pop("pts", None)
                        low.update({"t": ts, "phase": phase, "res": "lo"})
                        out.write(json.dumps(low) + "\n")
                        self.rows += 2
                        del small
                    del rgb  # pixels are dropped here; only numbers were written
        finally:
            self.info["fps"] = round(frames / max(0.001, time.monotonic() - t0), 1)
            cap.release()
            hi.close()
            lo.close()


def main() -> int:
    import tkinter as tk

    global PHASES
    paths = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not paths:
        print("usage: diagnose_eyes.py <output.jsonl> [--eyes]")
        return 2
    if "--eyes" in sys.argv:
        PHASES = EYE_PHASES
    out_path = Path(paths[0])
    out_path.parent.mkdir(parents=True, exist_ok=True)

    root = tk.Tk()
    root.title("ReFocus 감지 측정")
    root.geometry("760x400")
    root.attributes("-topmost", True)
    root.configure(bg="#F8F9FC")
    font = "Malgun Gothic"
    head = tk.Label(root, text="눈·고개 측정 (약 1분)", font=(font, 20, "bold"), bg="#F8F9FC", fg="#584AC5")
    head.pack(pady=(26, 6))
    body = tk.Label(
        root,
        text=(
            f"안내에 따라 {len(PHASES)}가지 자세를 차례로 취해 주세요.\n"
            "자세마다 4초 준비 후 '삐' 소리에 시작하고 '삐삐' 소리에 끝납니다.\n"
            "눈을 감는 단계는 소리로 끝을 알려 드립니다 (스피커를 켜 주세요).\n\n"
            "영상은 저장하지 않고, 눈꺼풀·고개 각도 숫자만 기록합니다.\n"
            "먼저 ReFocus에서 학습 세션을 '일시정지'해 주세요 (카메라를 같이 쓸 수 없습니다)."
        ),
        font=(font, 12),
        bg="#F8F9FC",
        fg="#1F2937",
        justify="center",
        wraplength=700,
    )
    body.pack(pady=6)
    count = tk.Label(root, text="", font=(font, 30, "bold"), bg="#F8F9FC", fg="#6C5DD3")
    count.pack(pady=4)
    state = {"capture": None, "done": False}

    def finish(ok: bool) -> None:
        state["done"] = ok
        cap: Capture | None = state["capture"]
        if cap is not None:
            cap.stop.set()
            cap.join(5)
        root.destroy()

    def run_phase(index: int) -> None:
        cap: Capture = state["capture"]
        if index >= len(PHASES):
            cap.phase = None
            head.config(text="측정이 끝났습니다. 고맙습니다!")
            body.config(text="창은 곧 닫힙니다.")
            count.config(text="")
            beep(3)
            root.after(1800, lambda: finish(True))
            return
        key, text, seconds, _closed = PHASES[index]
        head.config(text=f"{index + 1} / {len(PHASES)}  준비")
        body.config(text=f"다음 자세:\n\n{text}")
        cap.phase = None

        def prep(left: float) -> None:
            if left <= 0:
                beep(1)
                head.config(text=f"{index + 1} / {len(PHASES)}  측정 중")
                cap.phase = key
                hold(seconds)
                return
            count.config(text=f"{math.ceil(left)}")
            root.after(250, lambda: prep(left - 0.25))

        def hold(left: float) -> None:
            if left <= 0:
                cap.phase = None
                beep(2)
                run_phase(index + 1)
                return
            count.config(text=f"● {math.ceil(left)}")
            root.after(250, lambda: hold(left - 0.25))

        prep(PREP_S)

    BUSY_TEXT = (
        "카메라에서 얼굴이 보이지 않습니다.\n\n"
        "· ReFocus 학습 세션이 켜져 있으면 카메라를 같이 쓸 수 없습니다.\n"
        "  ReFocus 창이나 트레이에서 '일시정지'를 누른 뒤 다시 시도해 주세요.\n"
        "· 카메라 가림막이 닫혀 있거나 얼굴이 화면 밖이면 조정해 주세요."
    )

    def fail(text: str) -> None:
        cap = state["capture"]
        state["capture"] = None
        if cap is not None:
            state["last_info"] = dict(cap.info)
            cap.stop.set()
        head.config(text="카메라를 확인해 주세요")
        body.config(text=text)
        count.config(text="")
        button.config(state="normal", text="다시 시도")
        button.pack(pady=10)

    def start() -> None:
        button.config(state="disabled", text="카메라 여는 중…")
        head.config(text="카메라 확인 중")
        body.config(text="카메라를 열고 있습니다. 화면을 평소처럼 봐 주세요.")
        cap = Capture(out_path)
        state["capture"] = cap
        cap.start()
        began = time.monotonic()
        good = {"since": None}

        def wait() -> None:
            if state["capture"] is not cap:
                return
            if not cap.ready.is_set():
                root.after(150, wait)
                return
            if cap.error:
                fail(BUSY_TEXT if cap.error == "slow" else "카메라를 열 수 없습니다.\n다른 프로그램이 카메라를 쓰고 있는지 확인해 주세요.")
                return
            button.pack_forget()
            ratio, fps = cap.face_ratio, cap.live_fps
            body.config(text=f"얼굴 인식 {ratio * 100:.0f}%  ·  초당 {fps:.0f}프레임\n\n얼굴이 안정적으로 잡히면 자동으로 시작합니다.")
            if ratio >= 0.9 and fps >= 8:
                good["since"] = good["since"] or time.monotonic()
                if time.monotonic() - good["since"] >= 1.2:
                    state["precheck"] = {"face_ratio": round(ratio, 2), "fps": round(fps, 1), "brightness": round(cap.brightness, 1)}
                    run_phase(0)
                    return
            else:
                good["since"] = None
            if time.monotonic() - began > 14:
                state["precheck"] = {"face_ratio": round(ratio, 2), "fps": round(fps, 1), "brightness": round(cap.brightness, 1)}
                fail(BUSY_TEXT)
                return
            root.after(200, wait)

        wait()

    button = tk.Button(root, text="시작", font=(font, 14, "bold"), bg="#6C5DD3", fg="white", width=14, command=start)
    button.pack(pady=10)
    root.protocol("WM_DELETE_WINDOW", lambda: finish(False))
    root.mainloop()

    cap: Capture | None = state["capture"]
    print(json.dumps({"completed": bool(state["done"]), "rows": cap.rows if cap else 0,
                      "camera": cap.info if cap else state.get("last_info", {}), "precheck": state.get("precheck")}))
    return 0 if state["done"] else 3


if __name__ == "__main__":
    sys.exit(main())
