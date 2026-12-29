"""Real-device check for the expression LCD (DECISION DEC-046). Needs the board plugged in
and no other program holding its port (close the ReFocus app and any serial monitor first).

  python scripts/check_lcd.py [alert_seconds] [--flip | --upright] [--design=NAME]
  python scripts/check_lcd.py --eyes [seconds_each] [--design=NAME]
  python scripts/check_lcd.py --designs [seconds_each]

Lists the candidate ports, asks each one who it is, then shows the alert face for a few
seconds and returns to the calm face, through the same class the backend uses. It prints
what the firmware reports about itself. What the screen actually showed is for a person
to look at: this script cannot see it and its output is not evidence of the picture.

--flip draws the picture turned 180 degrees (board mounted with its USB connector on the
right), --upright the usual way. The board remembers the last one it was told. Without
either, the orientation it has is left alone. The app sends its own setting
(Settings > 표정 LCD) every time it connects, so that is what lasts.

--eyes shows, instead of the alert face, each way the two eyes can be drawn on their own
(DEC-049): as usual, both shut, the left eye shut, the right eye shut, wide, narrowed, one
eye wide. "Left" is the left of the screen as you look at it. No camera is used.

--design=NAME draws the eyes in one of the designs (DEC-050): round, pupil, pixel, cat, ring.
The board remembers it, like the orientation; without it the design the board has is left
alone. --designs shows every design in turn, the calm face and then the alert face, and
puts back the design the board had. The app sends its own setting every time it connects.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from refocus import config  # noqa: E402
from refocus.detection import EYE_NARROW, EYE_SHUT, EYE_USUAL, EYE_WIDE  # noqa: E402
from refocus.lcd import DESIGN_SINCE_VERSION, EYES_SINCE_VERSION, HELLO, LcdLink, find_ports, open_port  # noqa: E402

EYE_SHOW = [
    ("both as usual", (EYE_USUAL, EYE_USUAL)),
    ("both shut", (EYE_SHUT, EYE_SHUT)),
    ("left eye shut (a wink)", (EYE_SHUT, EYE_USUAL)),
    ("right eye shut (a wink)", (EYE_USUAL, EYE_SHUT)),
    ("both wide", (EYE_WIDE, EYE_WIDE)),
    ("both narrowed", (EYE_NARROW, EYE_NARROW)),
    ("left wide, right as usual", (EYE_WIDE, EYE_USUAL)),
    ("left narrowed, right wide", (EYE_NARROW, EYE_WIDE)),
]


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


def design_of(answer: str) -> str | None:
    """The design a board says it has ("design=3" in its answer), as a name; None if it does not say."""
    for word in answer.split():
        if word.startswith("design=") and word[7:].isdigit() and int(word[7:]) < len(config.LCD_DESIGNS):
            return config.LCD_DESIGNS[int(word[7:])]
    return None


def hold(link: LcdLink, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        link.step()  # repeats the state, as the backend does
        time.sleep(config.LCD_POLL_S)


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    eyes_only = "--eyes" in sys.argv
    all_designs = "--designs" in sys.argv
    seconds = float(args[0]) if args else (3.0 if eyes_only else 4.0)
    orientation = True if "--flip" in sys.argv else False if "--upright" in sys.argv else None
    design = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--design=")), None)
    if design is not None and design not in config.LCD_DESIGNS:
        print(f"no such design: {design}. One of: {', '.join(config.LCD_DESIGNS)}")
        return 1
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
    # The link always states an orientation and a design when it connects. To leave the
    # board's own choices alone, find out what it has first and state the same.
    answers = [peek(d) for d in devices]
    if orientation is None:
        orientation = any(" flip=1" in answer for answer in answers)
    had = next((name for name in map(design_of, answers) if name), config.DEFAULT_LCD_DESIGN)
    link.set_flip(orientation)
    link.set_design(design or had)
    link.step()
    if not link.connected:
        print("no port answered as a ReFocus display. Is the firmware flashed, and is the port free?")
        return 1
    port, device = link._port, link._device  # the script looks inside on purpose, to query the board
    print(f"{device}: {ask(port)}   (orientation: {'flipped' if orientation else 'upright'}, design: {design or had})")
    if (design or all_designs) and link._version < DESIGN_SINCE_VERSION:
        print(f"this firmware speaks protocol {link._version}: it has one design only. Flash firmware/ first.")
        link.close()
        return 1

    if all_designs:
        for name in config.LCD_DESIGNS:
            link.set_alert(False)
            link.set_design(name)
            link.step()
            time.sleep(0.2)
            print(f"{name:8s} calm  -> {ask(port)}")
            hold(link, seconds)
            link.set_alert(True)
            link.step()
            time.sleep(0.2)
            print(f"{name:8s} alert -> {ask(port)}")
            hold(link, 2.0)
        link.set_alert(False)
        link.set_design(had)
        link.step()
        time.sleep(0.2)
        print(f"{'put back':14s} -> {ask(port)}   (the design the board had: {had})")
        link.close()
        print("port released.")
        return 0

    if eyes_only:
        if link._version < EYES_SINCE_VERSION:
            print(f"this firmware speaks protocol {link._version}: it cannot draw each eye by itself. Flash firmware/ first.")
            link.close()
            return 1
        for name, steps in EYE_SHOW:
            link.set_lids(steps == (EYE_SHUT, EYE_SHUT))
            link.set_eyes(steps)
            link.step()
            time.sleep(0.2)
            print(f"{name:28s} -> {ask(port)}")
            hold(link, seconds)
        link.set_lids(None)
        link.set_eyes(None)
        link.step()
        time.sleep(0.2)
        print(f"{'handed back':28s} -> {ask(port)}   (the screen should show calm eyes that blink by themselves)")
        link.close()
        print("port released.")
        return 0

    link.set_alert(True)
    link.step()
    time.sleep(0.2)
    print(f"alert sent   -> {ask(port)}   (the screen should show red angry eyes for {seconds:.0f} s)")
    hold(link, seconds)

    link.set_alert(False)
    link.step()
    time.sleep(0.2)
    print(f"normal sent  -> {ask(port)}   (the screen should show calm blue eyes that blink)")
    link.close()
    print("port released.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
