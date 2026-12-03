#!/usr/bin/env python3
"""Duck the default output device through CoreAudio while Bolo records.

Long-lived helper for the runtime's quiet-audio worker (BOLO_QUIET_AUDIO with
BOLO_QUIET_AUDIO_METHOD=duck). It calls `AudioDeviceDuck`, the same CoreAudio
entry point macOS uses to duck other audio for system features, so the user's
volume slider and mute state are never touched. The symbol is exported by
CoreAudio but is not declared in the public SDK headers; the signature below
is `AudioDeviceDuck(AudioDeviceID, Float32 level, const AudioTimeStamp *start,
Float32 ramp)`, confirmed against a returned noErr, not against an Apple header.

Protocol, one request per stdin line, one reply per request on stdout:
  duck <level>   duck the default output device to <level> (0.0-1.0)
  unduck         restore the device that was ducked
  quit           unduck and exit
Replies: `ok <device_id>`, `skip <reason>`, or `err <reason> <status>`.

The helper restores audio when stdin closes (the runtime exited or crashed)
and on SIGTERM/SIGINT, so a dead runtime cannot leave the output ducked.
"""

import ctypes
import signal
import struct
import sys

CORE_AUDIO_PATH = "/System/Library/Frameworks/CoreAudio.framework/CoreAudio"
SYSTEM_OBJECT = 1
NO_ERR = 0
# Ramp 0.0 matches an instant duck and an instant restore.
RAMP_SECONDS = 0.0
FULL_LEVEL = 1.0


def _fourcc(code):
    return struct.unpack(">I", code.encode("ascii"))[0]


class _PropertyAddress(ctypes.Structure):
    _fields_ = [
        ("selector", ctypes.c_uint32),
        ("scope", ctypes.c_uint32),
        ("element", ctypes.c_uint32),
    ]


class CoreAudio:
    """The two CoreAudio calls the helper needs, behind a seam for tests."""

    def __init__(self, library=None):
        self._lib = library or ctypes.CDLL(CORE_AUDIO_PATH)
        self._lib.AudioObjectGetPropertyData.argtypes = [
            ctypes.c_uint32,
            ctypes.POINTER(_PropertyAddress),
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.c_void_p,
        ]
        self._lib.AudioObjectGetPropertyData.restype = ctypes.c_int32
        self._lib.AudioDeviceDuck.argtypes = [
            ctypes.c_uint32,
            ctypes.c_float,
            ctypes.c_void_p,
            ctypes.c_float,
        ]
        self._lib.AudioDeviceDuck.restype = ctypes.c_int32

    def default_output_device(self):
        """The default output device id, or None when it cannot be read."""
        address = _PropertyAddress(_fourcc("dOut"), _fourcc("glob"), 0)
        device = ctypes.c_uint32(0)
        size = ctypes.c_uint32(ctypes.sizeof(device))
        status = self._lib.AudioObjectGetPropertyData(
            SYSTEM_OBJECT,
            ctypes.byref(address),
            0,
            None,
            ctypes.byref(size),
            ctypes.byref(device),
        )
        if status != NO_ERR or device.value == 0:
            return None
        return device.value

    def duck(self, device, level):
        """Duck `device` to `level`; returns the OSStatus."""
        return self._lib.AudioDeviceDuck(device, level, None, RAMP_SECONDS)


def clamp_level(level):
    return min(1.0, max(0.0, level))


class Ducker:
    """Tracks the one device this helper ducked so it can restore exactly it."""

    def __init__(self, core):
        self._core = core
        self._ducked = None

    @property
    def ducked_device(self):
        return self._ducked

    def duck(self, level):
        if self._ducked is not None:
            return "skip already_ducked"
        device = self._core.default_output_device()
        if device is None:
            return "skip no_output_device"
        status = self._core.duck(device, clamp_level(level))
        if status != NO_ERR:
            return "err duck %d" % status
        self._ducked = device
        return "ok %d" % device

    def unduck(self):
        device = self._ducked
        if device is None:
            return "skip not_ducked"
        self._ducked = None
        status = self._core.duck(device, FULL_LEVEL)
        if status != NO_ERR:
            return "err unduck %d" % status
        return "ok %d" % device


def handle_line(ducker, line):
    """One protocol line to one reply; `None` means the helper should quit."""
    parts = line.split()
    if not parts:
        return "err empty 0"
    command = parts[0]
    if command == "duck":
        try:
            level = float(parts[1])
        except (IndexError, ValueError):
            return "err bad_level 0"
        return ducker.duck(level)
    if command == "unduck":
        return ducker.unduck()
    if command == "quit":
        return None
    return "err unknown_command 0"


def serve(ducker, stdin, stdout):
    """Answer requests until quit or EOF, then always restore audio."""
    try:
        for line in stdin:
            reply = handle_line(ducker, line)
            if reply is None:
                break
            stdout.write(reply + "\n")
            stdout.flush()
    finally:
        ducker.unduck()


def main():
    ducker = Ducker(CoreAudio())

    def restore_and_exit(_signum, _frame):
        ducker.unduck()
        sys.exit(0)

    signal.signal(signal.SIGTERM, restore_and_exit)
    signal.signal(signal.SIGINT, restore_and_exit)
    serve(ducker, sys.stdin, sys.stdout)


if __name__ == "__main__":
    main()
