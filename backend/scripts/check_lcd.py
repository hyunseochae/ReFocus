"""Real-device check for the expression LCD (DECISION DEC-046). Needs the board plugged in
and no other program holding its port (close the ReFocus app and any serial monitor first).

  python scripts/check_lcd.py [alert_seconds] [--flip | --upright]

Lists the candidate ports, asks each one who it is, then shows the alert face for a few
seconds and returns to the calm face, through the same class the backend uses. It prints
what the firmware reports about itself. What the screen actually showed is for a person
to look at: this script cannot see it and its output is not evidence of the picture.

--flip draws the picture turned 180 degrees (board mounted with its USB connector on the
right), --upright the usual way. The board remembers the last one it was told. Without
either, the orientation it has is left alone. The app sends its own setting
(Settings > 표정 LCD) every time it connects, so that is what lasts.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from refocus import config  # noqa: E402
from refocus.lcd import HELLO, LcdLink, find_ports, open_port  # noqa: E402


def ask(port) -> str:
    port.reset_input_buffer()
    port.write(HELLO)
    return port.readline().decode("ascii", "replace").strip()


def peek(device: str) -> str:
    """What the board on this port answers, or '' if it cannot be asked. Writes only '?'."""
    try:
        port = open_port(device)
    except Exception:
        return ""
    try:
        return ask(port)
    except Exception:
        return ""
    finally:
        port.close()


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    seconds = float(args[0]) if args else 4.0
    orientation = True if "--flip" in sys.argv else False if "--upright" in sys.argv else None
    try:
        import serial  # noqa: F401
    except ImportError:
        print("pyserial is not installed in this Python: pip install -r requirements.txt")
        return 1
    devices = find_ports()
    print("candidate ports:", devices or "none (is the board plugged in with a USB-A to C cable?)")
    if not devices:
        return 1

    link = LcdLink()
    # The link always states an orientation when it connects. To leave the board's own
    # choice alone, find out what it has first and state the same.
    if orientation is None:
        orientation = any(" flip=1" in answer for answer in (peek(d) for d in devices))
    link.set_flip(orientation)
    link.step()
    if not link.connected:
        print("no port answered as a ReFocus display. Is the firmware flashed, and is the port free?")
        return 1
    port, device = link._port, link._device  # the script looks inside on purpose, to query the board
    print(f"{device}: {ask(port)}   (orientation: {'flipped' if orientation else 'upright'})")

    link.set_alert(True)
    link.step()
    time.sleep(0.2)
    print(f"alert sent   -> {ask(port)}   (the screen should show red angry eyes for {seconds:.0f} s)")
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        link.step()  # repeats the state, as the backend does
        time.sleep(config.LCD_POLL_S)

    link.set_alert(False)
    link.step()
    time.sleep(0.2)
    print(f"normal sent  -> {ask(port)}   (the screen should show calm blue eyes that blink)")
    link.close()
    print("port released.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
