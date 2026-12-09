"""Keyboard / mouse activity as a sign of being awake (DECISION D-24).

Only the time since the last input event is read (Win32 GetLastInputInfo). Which keys were
pressed, what was typed and where the pointer is are never observed or stored.
"""

from __future__ import annotations

import sys


def system_idle_ms() -> int | None:
    """Milliseconds since the last keyboard or mouse input in this desktop session."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        now = ctypes.windll.kernel32.GetTickCount()
        return int((now - info.dwTime) & 0xFFFFFFFF)  # tick counts wrap at 32 bits
    except Exception:
        return None
