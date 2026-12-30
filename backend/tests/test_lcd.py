"""Unit · Integration — expression LCD (DECISION DEC-046).

A fake serial port stands in for the board: nothing here opens a real port or needs
pyserial. The display shows one bit (a drowsiness event is open) and is never required —
no hardware, a busy port, a foreign board or a pulled cable must leave detection alone."""

from __future__ import annotations

import sys

import pytest

from refocus import config, lcd
from refocus.errors import ApiError
from refocus.lcd import LcdLink, NullLcd
from refocus.orchestrator import Orchestrator

from conftest import DOZE_MS

ID = b"REFOCUS-LCD 3 state=0 lids=a flip=0 up=1234\r\n"  # firmware from before each eye had its own step
ID_V4 = b"REFOCUS-LCD 4 state=0 lids=a flip=0 up=1234\r\n"  # firmware from before there were several designs
ID_V5 = b"REFOCUS-LCD 5 state=0 lids=a flip=0 design=0 up=1234\r\n"
ID_V2 = b"REFOCUS-LCD 2 state=0 flip=0 up=1234\r\n"  # firmware from before the followed lids
ID_V1 = b"REFOCUS-LCD 1 state=0 up=1234\r\n"  # firmware from before the orientation bytes


class FakePort:
    """What the link needs from a pyserial port. Answers '?' with `reply`, if it has one."""

    def __init__(self, device: str, reply: bytes | None) -> None:
        self.device = device
        self.reply = reply
        self.written = bytearray()
        self.closed = False
        self.broken = False  # cable pulled: the next write fails
        self.skip_hellos = 0  # a board that is still booting misses this many questions
        self._inbox: list[bytes] = []

    def reset_input_buffer(self) -> None:
        self._inbox.clear()

    def write(self, data: bytes) -> int:
        if self.broken:
            raise OSError("device gone")
        self.written += data
        if data == b"?" and self.reply is not None:
            if self.skip_hellos > 0:
                self.skip_hellos -= 1
            else:
                self._inbox.append(self.reply)
        return len(data)

    def readline(self) -> bytes:
        return self._inbox.pop(0) if self._inbox else b""

    def close(self) -> None:
        self.closed = True

    @property
    def states(self) -> bytes:
        """The state bytes ('0' / '1') that reached the board, in order."""
        return bytes(b for b in self.written if b in b"01")

    @property
    def faces(self) -> bytes:
        """Every face byte ('0' / 'o' / 'c' / '1' / 'A'..'P') that reached the board, in order."""
        return bytes(b for b in self.written if b in b"0oc1ABCDEFGHIJKLMNOP")

    @property
    def flips(self) -> bytes:
        """The orientation bytes ('n' / 'f') that reached the board, in order."""
        return bytes(b for b in self.written if b in b"nf")

    @property
    def designs(self) -> bytes:
        """The design bytes ('q' .. 'u') that reached the board, in order."""
        return bytes(b for b in self.written if b in b"qrstu")


class Bench:
    """A fake USB bus and a clock the test moves by hand."""

    def __init__(self) -> None:
        self.t = 100.0
        self.plugged: dict[str, bytes | None] = {}  # device -> what it answers '?' with
        self.busy: set[str] = set()
        self.booting: dict[str, int] = {}
        self.opened: list[FakePort] = []
        self.scans = 0
        self.link = LcdLink(find=self._find, open_=self._open, now=lambda: self.t)

    def _find(self) -> list[str]:
        self.scans += 1
        return list(self.plugged)

    def _open(self, device: str) -> FakePort:
        if device in self.busy:
            raise PermissionError("access denied")
        port = FakePort(device, self.plugged[device])
        port.skip_hellos = self.booting.pop(device, 0)
        self.opened.append(port)
        return port

    def pass_after(self, seconds: float = 0.0) -> None:
        self.t += seconds
        self.link.step()

    @property
    def port(self) -> FakePort:
        return self.opened[-1]


@pytest.fixture
def bench() -> Bench:
    b = Bench()
    b.plugged["COM3"] = ID
    return b


@pytest.fixture
def bench4() -> Bench:
    b = Bench()
    b.plugged["COM3"] = ID_V4
    return b


@pytest.fixture
def bench5() -> Bench:
    b = Bench()
    b.plugged["COM3"] = ID_V5
    return b


# ----------------------------------------------------------------------------- the link
def test_connects_after_the_firmware_names_itself_and_shows_the_calm_face(bench):
    assert not bench.link.connected
    bench.pass_after()
    assert bench.link.connected
    assert bytes(bench.port.written) == b"?n0"  # asked first, then which way up, then the state


def test_a_state_is_sent_once_per_change_not_once_per_pass(bench):
    bench.pass_after()
    bench.link.set_alert(True)
    for _ in range(20):
        bench.pass_after(0.05)  # 1 s of passes, inside the keep-alive period
    assert bench.port.states == b"01"
    bench.link.set_alert(True)  # asking again for the same state changes nothing
    bench.pass_after(0.05)
    bench.link.set_alert(False)
    bench.pass_after(0.05)
    assert bench.port.states == b"010"


def test_the_current_state_is_repeated_at_the_keepalive_period(bench):
    bench.pass_after()
    bench.link.set_alert(True)
    bench.pass_after(0.1)
    assert bench.port.states == b"01"
    bench.pass_after(config.LCD_KEEPALIVE_S - 0.01)
    assert bench.port.states == b"01"
    bench.pass_after(0.01)
    assert bench.port.states == b"011"  # the firmware drops an alert it stops hearing about


def test_a_board_that_does_not_name_itself_is_never_written_to():
    b = Bench()
    b.plugged["COM7"] = b"ESP-ROM:esp32s3-20210327\r\n"  # some other ESP32-S3 project
    b.plugged["COM8"] = None  # says nothing at all
    b.link.set_alert(True)
    b.pass_after()
    assert not b.link.connected
    assert [bytes(p.written) for p in b.opened] == [b"?" * config.LCD_HELLO_TRIES] * 2
    assert all(p.closed for p in b.opened)


def test_the_right_board_is_picked_among_several():
    b = Bench()
    b.plugged["COM7"] = b"hello\r\n"
    b.plugged["COM9"] = ID
    b.pass_after()
    assert b.link.connected and b.port.device == "COM9" and b.port.states == b"0"
    assert b.opened[0].closed and b.opened[0].states == b""


def test_a_booting_board_gets_a_second_question(bench):
    bench.booting["COM3"] = 1
    bench.pass_after()
    assert bench.link.connected and bytes(bench.port.written) == b"??n0"


def test_no_display_is_not_an_error_and_is_looked_for_only_now_and_then():
    b = Bench()
    b.link.set_alert(True)
    for _ in range(40):
        b.pass_after(0.1)  # 4 s
    assert not b.link.connected and b.opened == []
    assert b.scans == 2  # at 0 s and at 3 s, not on every pass
    b.plugged["COM3"] = ID  # plugged in later, mid-alert
    b.pass_after(config.LCD_RESCAN_S)
    assert b.link.connected and b.port.states == b"1"


def test_a_port_another_program_holds_is_retried_later(bench):
    bench.busy.add("COM3")
    bench.pass_after()
    assert not bench.link.connected and bench.opened == []
    bench.busy.clear()
    bench.pass_after(config.LCD_RESCAN_S - 0.1)
    assert not bench.link.connected  # not before the next scan is due
    bench.pass_after(0.1)
    assert bench.link.connected


def test_a_pulled_cable_is_noticed_and_the_state_is_resent_after_replugging(bench):
    bench.pass_after()
    bench.link.set_alert(True)
    bench.pass_after(0.1)
    first = bench.port
    first.broken = True
    bench.pass_after(config.LCD_KEEPALIVE_S)  # the repeat fails
    assert not bench.link.connected and first.closed
    del bench.plugged["COM3"]
    bench.pass_after(config.LCD_RESCAN_S)
    assert not bench.link.connected
    bench.plugged["COM3"] = ID  # the board restarts with the calm face; the alert is still on
    bench.pass_after(config.LCD_RESCAN_S)
    assert bench.link.connected and bench.port is not first and bench.port.states == b"1"


def test_a_failing_scan_does_not_raise():
    def broken_scan():
        raise RuntimeError("driver hiccup")

    link = LcdLink(find=broken_scan, open_=lambda d: None, now=lambda: 0.0)
    link.step()
    assert not link.connected


def test_close_calms_the_face_and_releases_the_port(bench):
    bench.pass_after()
    bench.link.set_alert(True)
    bench.pass_after(0.1)
    port = bench.port
    bench.link.close()
    assert port.states == b"010" and port.closed and not bench.link.connected
    bench.link.set_alert(True)
    bench.pass_after(10)  # nothing reconnects after close
    assert len(bench.opened) == 1


def test_close_survives_a_dead_port(bench):
    bench.pass_after()
    bench.port.broken = True
    bench.link.close()
    assert bench.port.closed


def test_the_thread_delivers_a_change_without_waiting_for_the_poll(bench):
    import time

    bench.link._now = time.monotonic  # real time for the real thread
    bench.link.start()
    try:
        deadline = time.monotonic() + 2.0
        while not bench.opened and time.monotonic() < deadline:
            time.sleep(0.005)
        bench.link.set_alert(True)
        while bench.port.states != b"01" and time.monotonic() < deadline:
            time.sleep(0.005)
        assert bench.port.states == b"01"
    finally:
        bench.link.close()
    assert bench.port.states == b"010"


def test_without_pyserial_the_backend_runs_and_the_log_says_why(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "serial", None)  # import serial -> ImportError
    monkeypatch.setitem(sys.modules, "serial.tools", None)
    with pytest.raises(lcd.LcdUnavailable):
        lcd.find_ports()
    t = [0.0]
    link = LcdLink(now=lambda: t[0])  # the real scan, as the backend builds it
    with caplog.at_level("INFO", logger="refocus.lcd"):
        for _ in range(5):
            link.step()
            t[0] += config.LCD_RESCAN_S
    assert not link.connected
    said = [r.getMessage() for r in caplog.records]
    assert said == ["lcd pyserial is not installed, the display is not looked for"]  # once, not per retry


def test_every_message_is_a_single_byte():
    assert (lcd.NORMAL, lcd.ALERT, lcd.HELLO, lcd.UPRIGHT, lcd.FLIPPED) == (b"0", b"1", b"?", b"n", b"f")
    assert (lcd.LIDS_OPEN, lcd.LIDS_CLOSED) == (b"o", b"c")
    eyes = [lcd.eyes_byte(left, right) for left in range(3) for right in range(3)]
    assert b"".join(eyes) == b"ABCEFGIJK"  # nine faces, three steps for each eye, nothing else (DEC-052)
    assert not set(b"".join(eyes)) & set(b"01oc?nf")
    designs = b"".join(lcd.design_byte(name) for name in config.LCD_DESIGNS)
    assert designs == b"qrstu"  # one byte per design, in the order the firmware numbers them
    assert not set(designs) & (set(b"01oc?nf") | set(b"".join(eyes)))


# ----------------------------------------------------------------------------- followed lids (DEC-047)
def test_the_face_follows_the_lids_one_byte_per_change(bench):
    bench.pass_after()
    assert bench.port.faces == b"0"  # nobody is being watched: the board blinks by itself
    bench.link.set_lids(False)
    bench.pass_after(0.01)
    for closed in (True, True, False, False, True, False):  # frames: the same value repeats
        bench.link.set_lids(closed)
        bench.pass_after(0.067)
    assert bench.port.faces == b"0ococo"
    bench.link.set_lids(None)  # face lost, session paused
    bench.pass_after(0.067)
    assert bench.port.faces == b"0ococo0"


def test_an_open_event_outranks_the_lids_and_they_resume_after_it(bench):
    bench.pass_after()
    bench.link.set_lids(True)
    bench.pass_after(0.05)
    bench.link.set_alert(True)  # 2.0 s of closure: confirmed
    bench.pass_after(0.05)
    bench.link.set_lids(False)  # the eyes open while the alert is still on
    bench.pass_after(0.05)
    bench.link.set_lids(True)
    bench.pass_after(0.05)
    assert bench.port.faces == b"0c1"  # nothing but the alert face during the event
    bench.link.set_alert(False)
    bench.pass_after(0.05)
    assert bench.port.faces == b"0c1c"  # back to what the lids are doing now


def test_the_followed_face_is_repeated_like_any_other(bench):
    bench.pass_after()
    bench.link.set_lids(False)
    bench.pass_after(0.1)
    bench.pass_after(config.LCD_KEEPALIVE_S)
    assert bench.port.faces == b"0oo"  # the firmware hands the lids back after 10 s of silence


@pytest.mark.parametrize("old", [ID_V2, ID_V1])
def test_firmware_that_cannot_follow_lids_is_never_sent_them(old):
    b = Bench()
    b.plugged["COM3"] = old
    b.link.set_lids(True)
    b.pass_after()
    b.link.set_lids(False)
    b.pass_after(0.1)
    b.link.set_alert(True)
    b.pass_after(0.1)
    b.link.set_alert(False)
    b.pass_after(0.1)
    assert b.link.connected and b.port.faces == b"010"  # it would have ignored 'o' / 'c' and kept a stale face


def test_the_version_is_read_from_the_name_line():
    for line, version in ((ID, 3), (ID_V2, 2), (ID_V1, 1), (b"REFOCUS-LCD x\r\n", 1), (b"noise REFOCUS-LCD 12 a\r\n", 12)):
        port = FakePort("COM3", line)
        assert LcdLink._ask_name(port) == version
    assert LcdLink._ask_name(FakePort("COM3", b"ESP-ROM:esp32s3\r\n")) == 0
    assert LcdLink._ask_name(FakePort("COM3", None)) == 0


# ----------------------------------------------------------------------------- each eye by itself (DEC-049)
SHUT, NARROW, USUAL = 0, 1, 2


def test_the_byte_for_the_eyes_names_the_left_eye_first():
    assert lcd.eyes_byte(SHUT, SHUT) == b"A" and lcd.eyes_byte(USUAL, USUAL) == b"K" and lcd.eyes_byte(NARROW, NARROW) == b"F"
    assert lcd.eyes_byte(SHUT, USUAL) == b"C"  # the left eye of the screen shut: the user's own left, as in a mirror
    assert lcd.eyes_byte(USUAL, SHUT) == b"I"
    for bad in ((3, 0), (0, 3), (3, 3), (4, 0), (-1, 2)):  # 3 was "wide" until DEC-052: there is no byte for it now
        with pytest.raises(ValueError):
            lcd.eyes_byte(*bad)


def test_the_byte_still_has_two_bits_for_each_eye_as_the_firmware_reads_it():
    """Taking out the wide step did not move the others: firmware on a board (protocol 4, 5)
    splits the byte into two bits per eye, and must go on reading the same steps."""
    codes = set()
    for left in (SHUT, NARROW, USUAL):
        for right in (SHUT, NARROW, USUAL):
            code = lcd.eyes_byte(left, right)[0] - ord("A")
            assert (code >> 2, code & 3) == (left, right)
            codes.add(code)
    assert len(codes) == 9 and max(codes) == ord("K") - ord("A")


def watch(link, eyes, lids="same") -> None:
    """One camera frame as the orchestrator reports it: the lids for the judgement, and the eyes."""
    if lids == "same":
        lids = None if eyes is None else eyes == (SHUT, SHUT)
    link.set_lids(lids)
    link.set_eyes(eyes)


def test_the_face_follows_each_eye_one_byte_per_change(bench4):
    bench4.pass_after()
    assert bench4.port.faces == b"0"
    for eyes in ((USUAL, USUAL), (USUAL, USUAL), (SHUT, SHUT), (USUAL, USUAL), (NARROW, USUAL), (USUAL, NARROW), (NARROW, NARROW)):
        watch(bench4.link, eyes)
        bench4.pass_after(0.067)
    assert bench4.port.faces == b"0KAKGJF"
    watch(bench4.link, None)  # face lost, session paused
    bench4.pass_after(0.067)
    assert bench4.port.faces == b"0KAKGJF0"


def test_a_wink_is_shown_although_the_lids_were_not_judged(bench4):
    bench4.pass_after()
    watch(bench4.link, (USUAL, USUAL))
    bench4.pass_after(0.067)
    watch(bench4.link, (SHUT, USUAL), lids=None)  # one eye hidden: no frame for the judgement, a wink for the display
    bench4.pass_after(0.067)
    watch(bench4.link, (USUAL, USUAL))
    bench4.pass_after(0.067)
    assert bench4.port.faces == b"0KCK"


def test_an_open_event_outranks_the_eyes_too(bench4):
    bench4.pass_after()
    watch(bench4.link, (SHUT, SHUT))
    bench4.pass_after(0.05)
    bench4.link.set_alert(True)
    bench4.pass_after(0.05)
    watch(bench4.link, (NARROW, NARROW))
    bench4.pass_after(0.05)
    assert bench4.port.faces == b"0A1"
    bench4.link.set_alert(False)
    bench4.pass_after(0.05)
    assert bench4.port.faces == b"0A1F"


def test_the_eyes_are_repeated_like_any_other_face(bench4):
    bench4.pass_after()
    watch(bench4.link, (NARROW, USUAL))
    bench4.pass_after(0.1)
    bench4.pass_after(config.LCD_KEEPALIVE_S)
    assert bench4.port.faces == b"0GG"


def test_firmware_that_draws_both_lids_only_gets_open_or_closed(bench):
    bench.pass_after()
    for eyes, lids in (((NARROW, USUAL), False), ((SHUT, USUAL), None), ((SHUT, SHUT), True), ((NARROW, NARROW), False)):
        watch(bench.link, eyes, lids=lids)
        bench.pass_after(0.067)
    # Narrowed is "open" to it, and a wink is not shown at all: it blinks by itself meanwhile.
    assert bench.port.faces == b"0o0co"


@pytest.mark.parametrize("old", [ID_V2, ID_V1])
def test_firmware_that_cannot_follow_lids_is_never_sent_the_eyes_either(old):
    b = Bench()
    b.plugged["COM3"] = old
    watch(b.link, (SHUT, USUAL), lids=None)
    b.pass_after()
    watch(b.link, (NARROW, NARROW))
    b.pass_after(0.1)
    assert b.link.connected and b.port.faces == b"0"


def test_a_replugged_board_with_other_firmware_is_spoken_to_in_its_own_protocol(bench4):
    watch(bench4.link, (NARROW, USUAL))
    bench4.pass_after()
    assert bench4.port.faces == b"G"
    first = bench4.port
    first.broken = True
    bench4.plugged["COM3"] = ID  # the same port now answers as protocol 3
    bench4.pass_after(config.LCD_KEEPALIVE_S)
    bench4.pass_after(config.LCD_RESCAN_S)
    assert bench4.link.connected and bench4.port is not first and bench4.port.faces == b"o"


# ----------------------------------------------------------------------------- orientation
def test_the_orientation_goes_out_on_connection_and_once_per_change(bench):
    bench.link.set_flip(True)  # set before any display is there
    bench.pass_after()
    assert bytes(bench.port.written) == b"?f0"
    for _ in range(100):
        bench.pass_after(0.1)  # 10 s: the state is repeated, the orientation is not
    assert bench.port.flips == b"f" and len(bench.port.states) > 3
    bench.link.set_flip(True)  # same again: nothing
    bench.pass_after(0.05)
    bench.link.set_flip(False)
    bench.pass_after(0.05)
    assert bench.port.flips == b"fn"


def test_older_firmware_is_still_recognised():
    b = Bench()
    b.plugged["COM3"] = ID_V1  # it ignores 'n' / 'f'; states still work
    b.link.set_alert(True)
    b.pass_after()
    assert b.link.connected and b.port.states == b"1"


def test_turning_the_picture_does_not_disturb_an_alert(bench):
    bench.pass_after()
    bench.link.set_alert(True)
    bench.pass_after(0.1)
    bench.link.set_flip(True)
    bench.pass_after(0.1)
    assert bytes(bench.port.written) == b"?n01f"  # no extra state byte, the alert stays as it is


def test_a_replugged_board_is_told_the_orientation_again(bench):
    bench.link.set_flip(True)
    bench.pass_after()
    first = bench.port
    first.broken = True
    bench.pass_after(config.LCD_KEEPALIVE_S)
    assert not bench.link.connected
    bench.pass_after(config.LCD_RESCAN_S)
    assert bench.link.connected and bench.port is not first
    assert bytes(bench.port.written) == b"?f0"


def test_a_cable_pulled_while_the_orientation_is_sent_is_survived(bench):
    bench.pass_after()
    bench.port.broken = True
    bench.link.set_flip(True)
    bench.pass_after(0.05)  # the orientation write fails
    assert not bench.link.connected
    bench.pass_after(config.LCD_RESCAN_S)
    assert bench.link.connected and bytes(bench.port.written) == b"?f0"


# ----------------------------------------------------------------------------- eye designs (DEC-050)
def test_the_design_byte_follows_the_order_of_the_designs():
    assert config.LCD_DESIGNS[0] == config.DEFAULT_LCD_DESIGN == "round"  # what a board draws before it is told
    assert [lcd.design_byte(name) for name in ("round", "pupil", "pixel", "cat", "ring")] == [b"q", b"r", b"s", b"t", b"u"]
    for unknown in ("heart", "", "Round", "q"):
        with pytest.raises(ValueError):
            lcd.design_byte(unknown)


def test_the_design_goes_out_on_connection_and_once_per_change(bench5):
    bench5.pass_after()
    assert bytes(bench5.port.written) == b"?nq0"  # asked, which way up, which eyes, then the face
    bench5.link.set_design("cat")
    bench5.pass_after(0.05)
    for _ in range(100):
        bench5.pass_after(0.1)  # 10 s: the face is repeated, the design is not
    assert bench5.port.designs == b"qt" and len(bench5.port.states) > 3
    bench5.link.set_design("cat")  # same again: nothing
    bench5.pass_after(0.05)
    bench5.link.set_design("round")
    bench5.pass_after(0.05)
    assert bench5.port.designs == b"qtq"


def test_a_design_chosen_before_the_display_is_there_is_sent_when_it_connects(bench5):
    bench5.link.set_design("ring")
    bench5.link.set_flip(True)
    bench5.pass_after()
    assert bytes(bench5.port.written) == b"?fu0"


@pytest.mark.parametrize("old", [ID_V4, ID, ID_V2, ID_V1])
def test_firmware_with_one_design_is_never_sent_a_design(old):
    b = Bench()
    b.plugged["COM3"] = old
    b.link.set_design("pixel")
    b.pass_after()
    b.link.set_design("cat")
    for _ in range(50):
        b.pass_after(0.1)
    assert b.link.connected and b.port.designs == b""
    assert b.port.states.startswith(b"0")  # the rest of the link works as before


def test_changing_the_design_does_not_disturb_an_alert_or_the_followed_eyes(bench5):
    bench5.pass_after()
    bench5.link.set_alert(True)
    bench5.pass_after(0.1)
    bench5.link.set_design("pixel")
    bench5.pass_after(0.1)
    assert bytes(bench5.port.written) == b"?nq01s"  # no extra face byte, the alert stays as it is
    bench5.link.set_alert(False)
    bench5.link.set_lids(False)
    bench5.link.set_eyes((0, 2))  # a wink
    bench5.pass_after(0.1)
    bench5.link.set_design("ring")
    bench5.pass_after(0.1)
    assert bytes(bench5.port.written) == b"?nq01sCu"  # the eyes are followed the same way in any design


def test_a_replugged_board_is_told_the_design_again(bench5):
    bench5.link.set_design("cat")
    bench5.pass_after()
    first = bench5.port
    first.broken = True
    bench5.pass_after(config.LCD_KEEPALIVE_S)
    assert not bench5.link.connected
    bench5.pass_after(config.LCD_RESCAN_S)
    assert bench5.link.connected and bench5.port is not first
    assert bytes(bench5.port.written) == b"?nt0"


def test_a_board_replugged_with_newer_firmware_gets_the_design(bench4):
    bench4.link.set_design("pupil")
    bench4.pass_after()
    first = bench4.port
    assert first.designs == b""
    first.broken = True
    bench4.plugged["COM3"] = ID_V5  # the same port, reflashed
    bench4.pass_after(config.LCD_KEEPALIVE_S)
    bench4.pass_after(config.LCD_RESCAN_S)
    assert bench4.link.connected and bench4.port is not first and bench4.port.designs == b"r"


def test_a_cable_pulled_while_the_design_is_sent_is_survived(bench5):
    bench5.pass_after()
    bench5.port.broken = True
    bench5.link.set_design("ring")
    bench5.pass_after(0.05)  # the design write fails
    assert not bench5.link.connected
    bench5.pass_after(config.LCD_RESCAN_S)
    assert bench5.link.connected and bytes(bench5.port.written) == b"?nu0"


def test_an_unknown_design_is_refused_and_the_display_keeps_its_own(bench5):
    bench5.link.set_design("cat")
    with pytest.raises(ValueError):
        bench5.link.set_design("heart")
    bench5.pass_after()
    assert bench5.port.designs == b"t"


# ----------------------------------------------------------------------------- with sessions
class RecordingLcd(NullLcd):
    def __init__(self) -> None:
        self.calls: list[bool] = []
        self.flips: list[bool] = []
        self.designs: list[str] = []
        self.lids: list[bool | None] = []  # changes only; a repeat of the same value is not recorded
        self.lid_calls = 0
        self.eyes: list[tuple[int, int] | None] = []  # changes only, like the lids
        self.eye_calls = 0
        self.closed = 0

    def set_alert(self, on: bool) -> None:
        self.calls.append(on)

    def set_lids(self, closed: bool | None) -> None:
        self.lid_calls += 1
        if not self.lids or self.lids[-1] != closed:
            self.lids.append(closed)

    def set_eyes(self, steps: tuple[int, int] | None) -> None:
        self.eye_calls += 1
        if not self.eyes or self.eyes[-1] != steps:
            self.eyes.append(steps)

    def set_flip(self, on: bool) -> None:
        self.flips.append(on)

    def set_design(self, name: str) -> None:
        self.designs.append(name)

    def close(self) -> None:
        self.closed += 1


@pytest.fixture
def shown(rig) -> RecordingLcd:
    rig.orch.lcd = RecordingLcd()
    return rig.orch.lcd


def confirm(rig) -> str:
    rig.run(3_000)
    rig.close_eyes(DOZE_MS)
    assert rig.phase == "ALERTING"
    return rig.orch.event.eid


def test_the_alert_face_starts_at_confirmation_not_at_suspicion(rig, shown):
    rig.start()
    rig.run(3_000)
    rig.close_eyes(DOZE_MS - 150)  # suspected since 0.8 s and shut for almost a minute: not confirmed yet
    assert shown.calls == []
    rig.close_eyes(150)
    assert rig.phase == "ALERTING" and shown.calls == [True]
    rig.close_eyes(25_000)  # the mobile and PC stages do not touch the display again
    assert shown.calls == [True]


@pytest.mark.parametrize("answer", ["awake", "false_alarm"])
def test_the_face_calms_when_the_user_answers(rig, shown, answer):
    rig.start()
    eid = confirm(rig)
    rig.orch.ack(eid, answer, "cmd-1")
    assert shown.calls == [True, False] and rig.phase == "MONITORING"


def test_the_face_calms_when_open_eyes_are_estimated(rig, shown):
    rig.start()
    confirm(rig)
    rig.run(config.AWAKE_HOLD_MS + 200)
    assert rig.phase == "MONITORING" and shown.calls == [True, False]


@pytest.mark.parametrize("action", ["pause", "stop"])
def test_the_face_calms_when_the_session_is_paused_or_stopped(rig, shown, action):
    rig.start()
    confirm(rig)
    rig.orch.session_action(None, action)
    assert shown.calls == [True, False]


def test_the_face_calms_after_60s_without_a_response(rig, shown):
    rig.start()
    confirm(rig)
    rig.close_eyes(config.NO_RESPONSE_MS + 100)
    assert rig.phase == "PAUSED" and shown.calls == [True, False]


def test_the_face_calms_on_camera_loss_and_on_sleep(rig, shown):
    rig.start()
    confirm(rig)
    rig.orch.on_camera_error("disconnected")
    assert rig.phase == "DEVICE_ERROR" and shown.calls == [True, False]
    rig.orch.session_action(None, "resume")
    rig.run(config.COOLDOWN_MS + 5_000)
    rig.close_eyes(DOZE_MS)
    assert rig.phase == "ALERTING"
    rig.orch.power_suspend()
    assert shown.calls == [True, False, True, False]


def test_a_dry_run_in_the_check_window_never_shows_the_alert_face(rig, shown):
    rig.orch.check_start()
    rig.run(3_000)
    rig.close_eyes(5_000)  # confirmed in the check window, where nothing follows from it
    rig.orch.check_stop()
    assert shown.calls == []


def test_shutdown_releases_the_display(rig, shown):
    rig.start()
    confirm(rig)
    rig.orch.shutdown()
    assert shown.calls == [True, False] and shown.closed == 1


def test_a_session_runs_the_same_with_no_display(rig):
    assert isinstance(rig.orch.lcd, NullLcd)  # what every other test in the suite uses
    rig.start()
    eid = confirm(rig)
    rig.orch.ack(eid, "awake", "cmd-1")
    assert rig.phase == "MONITORING" and len(rig.events()) == 1


# ----------------------------------------------------------------------------- the setting
def test_the_flip_setting_is_off_by_default_and_reaches_the_display(rig, shown):
    assert rig.orch.get_settings()["lcd_flip"] is False
    assert rig.orch.update_settings({"lcd_flip": True})["lcd_flip"] is True
    assert shown.flips == [True]
    rig.orch.update_settings({"sensitivity": "high"})  # another setting does not resend it
    assert shown.flips == [True]
    rig.orch.update_settings({"lcd_flip": False})
    assert shown.flips == [True, False] and rig.orch.get_settings()["lcd_flip"] is False


@pytest.mark.parametrize("bad", [1, 0, "on", None, "f"])
def test_the_flip_setting_takes_only_true_or_false(rig, shown, bad):
    with pytest.raises(ApiError):
        rig.orch.update_settings({"lcd_flip": bad})
    assert shown.flips == [] and rig.orch.get_settings()["lcd_flip"] is False


def test_the_stored_orientation_is_given_to_the_display_at_start(rig):
    def boot() -> RecordingLcd:
        display = RecordingLcd()
        Orchestrator(
            db=rig.db, clock=rig.clock, paths=rig.paths, secrets=rig.secrets, camera=rig.camera, mic=rig.mic,
            push=rig.push, executor=rig.executor, sync_io=True, lcd=display,
        )
        return display

    assert boot().flips == [False]
    rig.orch.update_settings({"lcd_flip": True})
    assert boot().flips == [True]  # the next launch starts with what was saved


def test_the_flip_setting_can_be_changed_during_a_session_without_touching_it(rig, shown):
    rig.start()
    eid = confirm(rig)
    rig.orch.update_settings({"lcd_flip": True})
    assert rig.phase == "ALERTING" and rig.orch.event.eid == eid
    assert shown.calls == [True] and shown.flips == [True]


def test_the_flip_setting_through_the_local_api(rig, shown):
    from fastapi.testclient import TestClient

    from refocus.api import create_app

    token = "k" * 48
    client = TestClient(create_app(rig.orch, token), headers={config.AUTH_HEADER: token})
    assert client.get("/settings").json()["lcd_flip"] is False
    assert client.patch("/settings", json={"lcd_flip": True}).json()["lcd_flip"] is True
    assert client.patch("/settings", json={"lcd_flip": "yes"}).status_code == 422
    assert shown.flips == [True]


def test_the_design_setting_is_round_by_default_and_reaches_the_display(rig, shown):
    assert rig.orch.get_settings()["lcd_design"] == "round"
    assert rig.orch.update_settings({"lcd_design": "cat"})["lcd_design"] == "cat"
    assert shown.designs == ["cat"]
    rig.orch.update_settings({"lcd_flip": True})  # another setting does not resend it
    assert shown.designs == ["cat"] and shown.flips == [True]
    for name in config.LCD_DESIGNS:  # every design the firmware draws can be chosen
        assert rig.orch.update_settings({"lcd_design": name})["lcd_design"] == name
    assert shown.designs == ["cat", *config.LCD_DESIGNS]


@pytest.mark.parametrize("bad", ["heart", "", "Round", "q", 1, None, True, ["cat"]])
def test_the_design_setting_takes_only_a_known_design(rig, shown, bad):
    with pytest.raises(ApiError):
        rig.orch.update_settings({"lcd_design": bad})
    assert shown.designs == [] and rig.orch.get_settings()["lcd_design"] == "round"


def test_the_stored_design_is_given_to_the_display_at_start(rig):
    def boot() -> RecordingLcd:
        display = RecordingLcd()
        Orchestrator(
            db=rig.db, clock=rig.clock, paths=rig.paths, secrets=rig.secrets, camera=rig.camera, mic=rig.mic,
            push=rig.push, executor=rig.executor, sync_io=True, lcd=display,
        )
        return display

    assert boot().designs == ["round"]
    rig.orch.update_settings({"lcd_design": "ring"})
    assert boot().designs == ["ring"]  # the next launch starts with what was saved
    rig.db.set_setting("lcd_design", "a design this build does not have")
    assert boot().designs == ["round"]  # never a name the display link would refuse


def test_the_design_can_be_changed_during_a_session_without_touching_it(rig, shown):
    rig.start()
    eid = confirm(rig)
    rig.orch.update_settings({"lcd_design": "pixel"})
    assert rig.phase == "ALERTING" and rig.orch.event.eid == eid
    assert shown.calls == [True] and shown.designs == ["pixel"]


def test_the_design_setting_through_the_local_api(rig, shown):
    from fastapi.testclient import TestClient

    from refocus.api import create_app

    token = "k" * 48
    client = TestClient(create_app(rig.orch, token), headers={config.AUTH_HEADER: token})
    assert client.get("/settings").json()["lcd_design"] == "round"
    assert client.patch("/settings", json={"lcd_design": "pupil"}).json()["lcd_design"] == "pupil"
    assert client.patch("/settings", json={"lcd_design": "heart"}).status_code == 422
    assert shown.designs == ["pupil"]


# ----------------------------------------------------------------------------- lids from a session (DEC-047)
def test_the_display_is_told_the_lids_of_every_frame_of_a_session(rig, shown):
    rig.start()
    rig.run(1_000)
    assert shown.lids == [False]
    rig.close_eyes(150)  # a blink: three frames at the rig's 50 ms step
    rig.run(500)
    assert shown.lids == [False, True, False]
    assert shown.lid_calls == (1_000 + 150 + 500) // 50  # once per frame, nothing batched or delayed
    assert rig.events() == [] and shown.calls == []  # a blink is not a sign


def test_no_face_and_a_turned_face_are_not_shown_as_open_or_closed(rig, shown):
    rig.start()
    rig.run(1_000)
    rig.run(300, ear=None)
    rig.run(300)
    rig.run(300, turned=True)
    rig.run(300)
    assert shown.lids == [False, None, False, None, False]


def test_a_stalled_camera_stops_the_lids_instead_of_freezing_them(rig, shown):
    rig.start()
    rig.run(1_000)
    rig.close_eyes(200)
    assert shown.lids[-1] is True
    rig.run(config.MAX_FRAME_GAP_MS + 100, frames=False)  # time passes, no frame arrives
    assert shown.lids[-1] is None  # the last frame's closed lids are not kept on the screen


@pytest.mark.parametrize("action", ["pause", "stop"])
def test_pausing_or_stopping_hands_the_lids_back(rig, shown, action):
    rig.start()
    rig.run(1_000)
    rig.close_eyes(200)
    rig.orch.session_action(None, action)
    assert shown.lids[-1] is None
    calls = shown.lid_calls
    rig.run(1_000)  # frames after that are not judged at all
    assert shown.lid_calls == calls


def test_the_lids_keep_being_reported_through_an_alert(rig, shown):
    rig.start()
    eid = confirm(rig)
    assert shown.lids[-1] is True and shown.calls == [True]
    rig.run(500)
    assert shown.lids[-1] is False  # the link shows the alert face meanwhile; that is its job
    rig.orch.ack(eid, "awake", "cmd-1")
    rig.close_eyes(100)
    assert shown.lids[-1] is True


def test_a_dry_run_in_the_check_window_does_not_move_the_lids(rig, shown):
    rig.orch.check_start()
    rig.run(1_000)
    rig.close_eyes(500)
    rig.orch.check_stop()
    assert shown.lid_calls == 0


def test_looking_down_at_the_desk_does_not_close_the_displays_eyes(rig, shown):
    rig.start()
    rig.run(3_000)
    rig.run(2_000, ear=0.018, pitch=16.8)  # measured: keyboard, eyes open, lids hidden from the camera
    assert True not in shown.lids and shown.lids[-1] is None
    rig.run(500)
    assert shown.lids[-1] is False


# ----------------------------------------------------------------------------- each eye from a session (DEC-049)
def see(rig, frame_of, ms: int = 50) -> None:
    """One camera frame that the rig's own helpers cannot make."""
    rig.clock.advance(ms)
    rig.orch.on_frame(frame_of(rig.clock.now_ms()))
    rig.orch.tick()


def test_the_display_is_told_the_eyes_of_every_frame_of_a_session(rig, shown):
    rig.start()
    rig.run(1_000)
    assert shown.eyes == [(USUAL, USUAL)]
    rig.close_eyes(150)
    rig.run(500)
    assert shown.eyes == [(USUAL, USUAL), (SHUT, SHUT), (USUAL, USUAL)]
    assert shown.eye_calls == shown.lid_calls == (1_000 + 150 + 500) // 50  # once per frame, with the lids


def test_a_wink_reaches_the_display_and_nothing_else(rig, shown):
    from refocus.detection import Frame

    rig.start()
    rig.run(3_000)
    for _ in range(40):  # two seconds of one eye shut
        see(rig, lambda t: Frame(t_ms=t, valid=False, invalid_reason="occluded", ear_left=0.03, ear_right=0.30, pitch_deg=0.0, yaw_deg=0.0))
    assert shown.eyes[-1] == (SHUT, USUAL) and shown.lids[-1] is None
    assert rig.events() == [] and shown.calls == [] and rig.phase == "MONITORING"  # a wink is no sign of drowsiness
    rig.run(200)
    assert shown.eyes[-1] == (USUAL, USUAL)


def test_one_eye_narrowed_reaches_the_display(rig, shown):
    from refocus.detection import Frame

    rig.start()
    rig.run(3_000)  # the session learns how open these eyes usually are
    for _ in range(6):
        see(rig, lambda t: Frame(t_ms=t, valid=True, ear=0.24, ear_left=0.18, ear_right=0.30, pitch_deg=0.0, yaw_deg=0.0))
    assert shown.eyes[-1] == (NARROW, USUAL)


def test_eyes_opened_wide_do_not_make_the_displays_eyes_grow(rig, shown):
    """DEC-052: the display is never told a step above "as usual"."""
    from refocus.detection import Frame

    rig.start()
    rig.run(3_000)
    for _ in range(20):  # a second of both eyes far wider open than this session has seen them
        see(rig, lambda t: Frame(t_ms=t, valid=True, ear=0.45, ear_left=0.45, ear_right=0.45, pitch_deg=0.0, yaw_deg=0.0))
    assert shown.eyes == [(USUAL, USUAL)]  # nothing changed on the display at all
    assert rig.events() == [] and shown.calls == []


@pytest.mark.parametrize("action", ["pause", "stop"])
def test_pausing_or_stopping_hands_the_eyes_back(rig, shown, action):
    rig.start()
    rig.run(1_000)
    rig.orch.session_action(None, action)
    assert shown.eyes[-1] is None
    calls = shown.eye_calls
    rig.run(1_000)
    assert shown.eye_calls == calls


def test_a_stalled_camera_stops_the_eyes_instead_of_freezing_them(rig, shown):
    rig.start()
    rig.run(1_000)
    rig.close_eyes(200)
    assert shown.eyes[-1] == (SHUT, SHUT)
    rig.run(config.MAX_FRAME_GAP_MS + 100, frames=False)
    assert shown.eyes[-1] is None


def test_a_dry_run_in_the_check_window_does_not_move_the_eyes(rig, shown):
    rig.orch.check_start()
    rig.run(1_000)
    rig.close_eyes(500)
    rig.orch.check_stop()
    assert shown.eye_calls == 0
