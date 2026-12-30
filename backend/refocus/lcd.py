"""Expression LCD (DECISION DEC-046): an optional USB display that mirrors the user's eyes.

A Waveshare ESP32-S3-LCD-1.47B on a USB serial port draws a pair of eyes (firmware/). The
backend tells it which face to show, one byte:
  b"1"        a drowsiness event is open                    -> red angry eyes
  b"A".."K"   a session is watching: each of the user's eyes in one of three steps
              (shut, narrowed, as usual)                    -> calm eyes drawn that way (DEC-049;
              a fourth step, wide, was taken out by DEC-052 and is never sent)
  b"o" b"c"   the same for firmware that knows only both lids open / both closed (DEC-047)
  b"0"        anything else                                 -> calm eyes that blink by themselves
and, from the user's settings, which way up to draw it — b"n" upright (USB connector on the
left) or b"f" turned 180 degrees — and which eyes to draw: b"q" .. b"u", one of
config.LCD_DESIGNS (DEC-050). Those bytes are all that leaves the PC on this link: one
of three steps per eye, never a frame, a landmark, a measurement, a score, a transcript or
a name. The only thing read back is the line the firmware answers b"?" with.

The display is never required. No hardware, no pyserial, a port another program holds or
a cable pulled mid-session only mean the display is not updated; detection and alerts do
not notice. All serial I/O happens on this module's own thread, so a stalled port can
never hold the orchestrator's lock.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Iterable

from . import config

log = logging.getLogger("refocus.lcd")

NORMAL = b"0"
ALERT = b"1"
LIDS_OPEN = b"o"
LIDS_CLOSED = b"c"
HELLO = b"?"
UPRIGHT = b"n"
FLIPPED = b"f"
LIDS_SINCE_VERSION = 3  # older firmware ignores b"o" / b"c" and would be left showing a stale face
EYES_SINCE_VERSION = 4  # ... and firmware before this one ignores the bytes for each eye
EYE_STEPS = 3  # shut, narrowed, as usual — the numbering of refocus.detection
# The byte keeps two bits for each eye, as protocol 4 laid it out when there was a fourth
# step. Firmware on a board decodes it that way, so the layout stays although 3 is not sent.
_EYE_SLOTS = 4
_EYES_BASE = ord("A")
DESIGN_SINCE_VERSION = 5  # firmware before this one has one design and ignores the bytes for others
_DESIGN_BASE = ord("q")


def eyes_byte(left: int, right: int) -> bytes:
    """The face byte for the two eyes as the user sees the display: `left` is drawn on the
    left of the screen and is the user's own left eye, as in a mirror. One of nine bytes
    between b"A" (both shut) and b"K" (both as usual)."""
    if not (0 <= left < EYE_STEPS and 0 <= right < EYE_STEPS):
        raise ValueError("an eye is drawn in one of three steps")
    return bytes([_EYES_BASE + left * _EYE_SLOTS + right])


def design_byte(name: str) -> bytes:
    """The byte that tells the board which eyes to draw: b"q" for the first of
    config.LCD_DESIGNS, b"r" for the next, and so on."""
    if name not in config.LCD_DESIGNS:
        raise ValueError("not one of the eye designs")
    return bytes([_DESIGN_BASE + config.LCD_DESIGNS.index(name)])


class NullLcd:
    """No display at all: automated tests and REFOCUS_LCD=off."""

    connected = False

    def start(self) -> None:
        pass

    def set_alert(self, on: bool) -> None:
        pass

    def set_lids(self, closed: bool | None) -> None:
        pass

    def set_eyes(self, steps: tuple[int, int] | None) -> None:
        pass

    def set_flip(self, on: bool) -> None:
        pass

    def set_design(self, name: str) -> None:
        pass

    def close(self) -> None:
        pass


class LcdUnavailable(Exception):
    """The display cannot be looked for at all. The text goes to the log as it is."""


def find_ports() -> list[str]:
    """Serial ports whose USB IDs match the board."""
    try:
        from serial.tools import list_ports
    except ImportError:
        raise LcdUnavailable("pyserial is not installed, the display is not looked for") from None
    return [p.device for p in list_ports.comports() if (p.vid, p.pid) in config.LCD_USB_IDS]


def open_port(device: str) -> Any:
    import serial

    port = serial.Serial()
    port.port = device
    port.baudrate = config.LCD_BAUD
    port.timeout = config.LCD_READ_TIMEOUT_S
    port.write_timeout = config.LCD_WRITE_TIMEOUT_S
    # Leave the modem lines low: on this chip a DTR/RTS edge is the reset signal.
    port.dtr = False
    port.rts = False
    port.open()
    return port


def _close_quietly(port: Any) -> None:
    if port is not None:
        try:
            port.close()
        except Exception:
            pass


class LcdLink:
    """Keeps the display, when there is one, showing the state asked for with set_alert()."""

    def __init__(
        self,
        find: Callable[[], Iterable[str]] = find_ports,
        open_: Callable[[str], Any] = open_port,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._find = find
        self._open = open_
        self._now = now
        self._want_alert = False
        self._want_lids: bool | None = None  # None: not being watched. False: open. True: closed.
        self._want_eyes: tuple[int, int] | None = None  # the same frame eye by eye; also set for a wink
        self._want_flip = False
        self._want_design = design_byte(config.DEFAULT_LCD_DESIGN)
        self._version = 0  # what the connected firmware said it speaks
        self._port: Any = None
        self._device: str | None = None
        self._sent: bytes | None = None
        self._sent_flip: bytes | None = None
        self._sent_design: bytes | None = None
        self._last_write_s = 0.0
        self._next_scan_s = float("-inf")
        self._said: str | None = None
        self._io = threading.Lock()  # one pass at a time; close() waits for the pass in progress
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def connected(self) -> bool:
        return self._port is not None

    # ------------------------------------------------------------------ called by the orchestrator
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="refocus-lcd", daemon=True)
            self._thread.start()

    def set_alert(self, on: bool) -> None:
        """Records what the display should show and returns at once. Never touches the port."""
        on = bool(on)
        if on != self._want_alert:
            self._want_alert = on
            self._wake.set()

    def set_lids(self, closed: bool | None) -> None:
        """The user's lids in the frame just judged: True closed, False open, None not observed
        (no session, no face, judgement held). Called once per camera frame; returns at once."""
        if closed is not None:
            closed = bool(closed)
        if closed != self._want_lids:
            self._want_lids = closed
            self._wake.set()

    def set_eyes(self, steps: tuple[int, int] | None) -> None:
        """The same frame eye by eye: (the user's left, the user's right), each 0 shut .. 2
        as usual; None when the eyes were not observed. Called once per camera frame, with
        set_lids; returns at once."""
        if steps is not None:
            steps = (int(steps[0]), int(steps[1]))
        if steps != self._want_eyes:
            self._want_eyes = steps
            self._wake.set()

    def set_flip(self, on: bool) -> None:
        """Which way up the picture is drawn (the user's setting). Returns at once, like set_alert."""
        on = bool(on)
        if on != self._want_flip:
            self._want_flip = on
            self._wake.set()

    def set_design(self, name: str) -> None:
        """Which eyes are drawn (the user's setting), one of config.LCD_DESIGNS; any other
        name is a ValueError. Returns at once, like set_alert."""
        want = design_byte(name)
        if want != self._want_design:
            self._want_design = want
            self._wake.set()

    def close(self) -> None:
        """App quit: calm the face and release the port."""
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(2.0)
            self._thread = None
        # If a pass is still stuck in a slow port, leave it: the thread is a daemon and the
        # firmware calms an alert by itself once the repeats stop.
        if not self._io.acquire(timeout=2.0):
            return
        try:
            if self._port is not None:
                try:
                    self._port.write(NORMAL)
                except Exception:
                    pass
                self._drop(None)
        finally:
            self._io.release()

    # ------------------------------------------------------------------ the link's own thread
    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:  # a display fault is never worth a dead thread
                log.exception("lcd pass failed")
            self._wake.wait(config.LCD_POLL_S)
            self._wake.clear()

    def step(self) -> None:
        """One pass: look for the display if there is none, then bring it up to date."""
        with self._io:
            if self._stop.is_set():
                return
            now = self._now()
            if self._port is None:
                if now < self._next_scan_s:
                    return
                self._next_scan_s = now + config.LCD_RESCAN_S
                self._connect()
                if self._port is None:
                    return
                now = self._now()
            # Orientation first, so a board that was just plugged in turns before it is seen.
            # It goes out on a change and after every (re)connection; the board keeps it.
            flip = FLIPPED if self._want_flip else UPRIGHT
            if flip != self._sent_flip:
                if not self._write(flip, now):
                    return
                self._sent_flip = flip
            # The design likewise: on a change and after every (re)connection, and the board
            # keeps it. Firmware with a single design is not sent a byte it does not know.
            design = self._want_design
            if design != self._sent_design and self._version >= DESIGN_SINCE_VERSION:
                if not self._write(design, now):
                    return
                self._sent_design = design
            want = self._face()
            if want != self._sent or now - self._last_write_s >= config.LCD_KEEPALIVE_S:
                if self._write(want, now):
                    self._sent, self._last_write_s = want, now

    def _face(self) -> bytes:
        """The one face byte for the present moment. An open event outranks the eyes."""
        if self._want_alert:
            return ALERT
        eyes = self._want_eyes
        if eyes is not None and self._version >= EYES_SINCE_VERSION:
            return eyes_byte(*eyes)
        lids = self._want_lids
        if lids is None or self._version < LIDS_SINCE_VERSION:
            return NORMAL
        return LIDS_CLOSED if lids else LIDS_OPEN

    def _connect(self) -> None:
        try:
            devices = list(self._find())
        except LcdUnavailable as exc:
            self._say(str(exc))
            return
        except Exception as exc:
            self._say(f"port scan failed ({type(exc).__name__})")
            return
        if not devices:
            self._say("no display found")
            return
        for device in devices:
            port = None
            try:
                port = self._open(device)
                version = self._ask_name(port)
            except Exception as exc:  # busy, access denied, unplugged between scan and open
                _close_quietly(port)
                self._say(f"{device}: cannot be opened ({type(exc).__name__})")
                continue
            if version:
                self._port, self._device, self._sent, self._sent_flip = port, device, None, None
                self._sent_design = None
                self._version = version
                self._say(f"{device}: display connected (protocol {version})")
                return
            _close_quietly(port)
            self._say(f"{device}: not a ReFocus display, left alone")

    @staticmethod
    def _ask_name(port: Any) -> int:
        """The protocol version the firmware names itself with, 0 if it does not name itself.
        Nothing but '?' is written before that."""
        port.reset_input_buffer()
        for _ in range(config.LCD_HELLO_TRIES):
            port.write(HELLO)
            text = port.readline().decode("ascii", "replace")
            at = text.find(config.LCD_ID_PREFIX)
            if at >= 0:
                digits = text[at + len(config.LCD_ID_PREFIX):].split(" ", 1)[0].strip()
                return int(digits) if digits.isdigit() and int(digits) > 0 else 1
        return 0

    def _write(self, payload: bytes, now: float) -> bool:
        try:
            self._port.write(payload)
        except Exception as exc:  # unplugged, or the board stopped reading
            self._drop(f"{self._device}: display lost ({type(exc).__name__})")
            self._next_scan_s = now + config.LCD_RESCAN_S
            return False
        return True

    def _drop(self, why: str | None) -> None:
        _close_quietly(self._port)
        self._port, self._device, self._sent, self._sent_flip = None, None, None, None
        self._sent_design = None
        self._version = 0
        if why:
            self._say(why)

    def _say(self, text: str) -> None:
        """Log a change of situation once, not on every retry."""
        if text != self._said:
            self._said = text
            log.info("lcd %s", text)
