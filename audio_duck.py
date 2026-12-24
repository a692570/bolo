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
  mic            report other processes capturing microphone input
  quit           unduck and exit
Replies: `ok <device_id>`, `skip <reason>`, or `err <reason> <status>`.
`mic` answers `ok idle`, `ok in_use <bundle_id>[,<bundle_id>...]`, or
`err mic_unavailable <status>`.

The `mic` check reads Core Audio process objects (macOS 14.2 and later:
kAudioHardwarePropertyProcessObjectList, then each process's
kAudioProcessPropertyIsRunningInput, input devices, PID and bundle ID). A
process with no input device is not using a microphone: macOS's
MediaRemoteUIService reports running input for hours that way. Bolo's own
processes are left out by PID: the runtime named in BOLO_PARENT_PID (or this helper's
parent when it is unset), this helper, and anything descended from the
runtime, such as the Python helpers it launched. The runtime captures the
microphone itself, so its own recording never counts as a call. Only bundle
IDs are reported, never audio or text.

The helper restores audio when stdin closes (the runtime exited or crashed)
and on SIGTERM/SIGINT, so a dead runtime cannot leave the output ducked.
"""

import ctypes
import os
import re
import signal
import struct
import sys

CORE_AUDIO_PATH = "/System/Library/Frameworks/CoreAudio.framework/CoreAudio"
CORE_FOUNDATION_PATH = (
    "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
)
LIBPROC_PATH = "/usr/lib/libproc.dylib"
SYSTEM_OBJECT = 1
NO_ERR = 0
# Ramp 0.0 matches an instant duck and an instant restore.
RAMP_SECONDS = 0.0
FULL_LEVEL = 1.0
# Core Audio process object selectors (AudioHardware.h, macOS 14.2+).
PROCESS_OBJECT_LIST = "prs#"
PROCESS_PID = "ppid"
PROCESS_BUNDLE_ID = "pbid"
PROCESS_IS_RUNNING_INPUT = "piri"
PROCESS_DEVICES = "pdv#"
CF_STRING_ENCODING_UTF8 = 0x08000100
# libproc flavor that returns struct proc_bsdshortinfo (sys/proc_info.h).
PROC_PIDT_SHORTBSDINFO = 13
# Parent chains on macOS are short; the cap only guards against a loop.
MAX_ANCESTOR_DEPTH = 32


def _fourcc(code):
    return struct.unpack(">I", code.encode("ascii"))[0]


class _PropertyAddress(ctypes.Structure):
    _fields_ = [
        ("selector", ctypes.c_uint32),
        ("scope", ctypes.c_uint32),
        ("element", ctypes.c_uint32),
    ]


class _ShortBSDInfo(ctypes.Structure):
    """struct proc_bsdshortinfo from sys/proc_info.h."""

    _fields_ = [
        ("pid", ctypes.c_uint32),
        ("ppid", ctypes.c_uint32),
        ("pgid", ctypes.c_uint32),
        ("status", ctypes.c_uint32),
        ("comm", ctypes.c_char * 16),
        ("flags", ctypes.c_uint32),
        ("uid", ctypes.c_uint32),
        ("gid", ctypes.c_uint32),
        ("ruid", ctypes.c_uint32),
        ("rgid", ctypes.c_uint32),
        ("svuid", ctypes.c_uint32),
        ("svgid", ctypes.c_uint32),
        ("rfu", ctypes.c_uint32),
    ]


class CoreAudio:
    """The CoreAudio calls the helper needs, behind a seam for tests."""

    def __init__(self, library=None, foundation=None):
        self._lib = library or ctypes.CDLL(CORE_AUDIO_PATH)
        self._cf = foundation or ctypes.CDLL(CORE_FOUNDATION_PATH)
        self._lib.AudioObjectGetPropertyDataSize.argtypes = [
            ctypes.c_uint32,
            ctypes.POINTER(_PropertyAddress),
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        self._lib.AudioObjectGetPropertyDataSize.restype = ctypes.c_int32
        self._cf.CFStringGetLength.argtypes = [ctypes.c_void_p]
        self._cf.CFStringGetLength.restype = ctypes.c_long
        self._cf.CFStringGetMaximumSizeForEncoding.argtypes = [
            ctypes.c_long,
            ctypes.c_uint32,
        ]
        self._cf.CFStringGetMaximumSizeForEncoding.restype = ctypes.c_long
        self._cf.CFStringGetCString.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_long,
            ctypes.c_uint32,
        ]
        self._cf.CFStringGetCString.restype = ctypes.c_ubyte
        self._cf.CFRelease.argtypes = [ctypes.c_void_p]
        self._cf.CFRelease.restype = None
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

    def _read(self, object_id, selector, value):
        """Read one fixed-size global property into `value`; the OSStatus."""
        address = _PropertyAddress(_fourcc(selector), _fourcc("glob"), 0)
        size = ctypes.c_uint32(ctypes.sizeof(value))
        return self._lib.AudioObjectGetPropertyData(
            object_id,
            ctypes.byref(address),
            0,
            None,
            ctypes.byref(size),
            ctypes.byref(value),
        )

    def _process_objects(self):
        """`(status, ids)`; ids is None when the list cannot be read, which
        is the case before macOS 14.2."""
        address = _PropertyAddress(_fourcc(PROCESS_OBJECT_LIST), _fourcc("glob"), 0)
        size = ctypes.c_uint32(0)
        status = self._lib.AudioObjectGetPropertyDataSize(
            SYSTEM_OBJECT, ctypes.byref(address), 0, None, ctypes.byref(size)
        )
        if status != NO_ERR:
            return status, None
        count = size.value // ctypes.sizeof(ctypes.c_uint32)
        if count == 0:
            return NO_ERR, []
        ids = (ctypes.c_uint32 * count)()
        status = self._lib.AudioObjectGetPropertyData(
            SYSTEM_OBJECT,
            ctypes.byref(address),
            0,
            None,
            ctypes.byref(size),
            ctypes.byref(ids),
        )
        if status != NO_ERR:
            return status, None
        filled = size.value // ctypes.sizeof(ctypes.c_uint32)
        return NO_ERR, list(ids[:filled])

    def _bundle_id(self, process):
        """The process's bundle ID, or "" when it has none or cannot be read."""
        ref = ctypes.c_void_p(None)
        if self._read(process, PROCESS_BUNDLE_ID, ref) != NO_ERR or not ref.value:
            return ""
        try:
            length = self._cf.CFStringGetLength(ref)
            capacity = (
                self._cf.CFStringGetMaximumSizeForEncoding(
                    length, CF_STRING_ENCODING_UTF8
                )
                + 1
            )
            buffer = ctypes.create_string_buffer(capacity)
            if not self._cf.CFStringGetCString(
                ref, buffer, capacity, CF_STRING_ENCODING_UTF8
            ):
                return ""
            return buffer.value.decode("utf-8", "replace")
        finally:
            # The property hands back a retained CFString.
            self._cf.CFRelease(ref)

    def _has_input_device(self, process):
        """Whether the process is using an input device. An unreadable list
        counts as yes: missing a call is worse than skipping one duck."""
        address = _PropertyAddress(_fourcc(PROCESS_DEVICES), _fourcc("inpt"), 0)
        size = ctypes.c_uint32(0)
        status = self._lib.AudioObjectGetPropertyDataSize(
            process, ctypes.byref(address), 0, None, ctypes.byref(size)
        )
        return status != NO_ERR or size.value > 0

    def input_processes(self):
        """`(status, entries)` for processes capturing from an input device.

        Each entry is `(pid, bundle_id)`; pid is None when it cannot be read
        and bundle_id is "" when the process has none. entries is None when
        Core Audio does not report process objects (before macOS 14.2, or an
        empty list). A process whose input state cannot be read is left out:
        it most likely just exited.
        """
        status, processes = self._process_objects()
        if processes is None:
            return status, None
        if not processes:
            # This helper is a Core Audio client itself, so a list without
            # even this process means the system is not reporting them.
            return NO_ERR, None
        entries = []
        for process in processes:
            running = ctypes.c_uint32(0)
            if self._read(process, PROCESS_IS_RUNNING_INPUT, running) != NO_ERR:
                continue
            if running.value == 0 or not self._has_input_device(process):
                continue
            pid = ctypes.c_int32(0)
            readable = self._read(process, PROCESS_PID, pid) == NO_ERR
            entries.append(
                (pid.value if readable and pid.value > 0 else None,
                 self._bundle_id(process))
            )
        return NO_ERR, entries


class LibProc:
    """Parent PID lookups through libproc, behind a seam for tests."""

    def __init__(self, library=None):
        self._lib = library or ctypes.CDLL(LIBPROC_PATH)
        self._lib.proc_pidinfo.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint64,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        self._lib.proc_pidinfo.restype = ctypes.c_int

    def parent_of(self, pid):
        """The parent PID of `pid`, or None when it cannot be read."""
        info = _ShortBSDInfo()
        size = ctypes.sizeof(info)
        written = self._lib.proc_pidinfo(
            pid, PROC_PIDT_SHORTBSDINFO, 0, ctypes.byref(info), size
        )
        if written != size:
            return None
        return info.ppid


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


def bolo_pids(environ, own_pid, parent_pid):
    """PIDs that are Bolo itself: the runtime and this helper.

    The runtime passes its PID in BOLO_PARENT_PID, as it does for its other
    helpers; without it the runtime is this helper's parent.
    """
    try:
        runtime = int(environ.get("BOLO_PARENT_PID") or "0")
    except ValueError:
        runtime = 0
    return {own_pid, runtime if runtime > 0 else parent_pid}


def is_bolo_process(pid, own_pids, parent_of):
    """True when `pid` is one of `own_pids` or descends from one of them."""
    current = pid
    seen = set()
    for _ in range(MAX_ANCESTOR_DEPTH):
        if current in own_pids:
            return True
        if current is None or current <= 1 or current in seen:
            return False
        seen.add(current)
        current = parent_of(current)
    return False


def _label(pid, bundle_id):
    """A log-safe name for a process: its bundle ID, else its PID."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", bundle_id or "")
    if cleaned:
        return cleaned
    return "pid:%d" % pid if pid is not None else "unknown"


def other_mic_users(entries, own_pids, parent_of):
    """Names of capturing processes that are not Bolo, in first-seen order.

    A process whose PID cannot be read counts as someone else: missing a
    call is worse than skipping one duck.
    """
    names = []
    for pid, bundle_id in entries:
        if pid is not None and is_bolo_process(pid, own_pids, parent_of):
            continue
        name = _label(pid, bundle_id)
        if name not in names:
            names.append(name)
    return names


class MicCheck:
    """Answers the `mic` request from Core Audio's process objects."""

    def __init__(self, core, own_pids, parent_of):
        self._core = core
        self._own_pids = own_pids
        self._parent_of = parent_of

    def reply(self):
        status, entries = self._core.input_processes()
        if entries is None:
            return "err mic_unavailable %d" % status
        users = other_mic_users(entries, self._own_pids, self._parent_of)
        if not users:
            return "ok idle"
        return "ok in_use " + ",".join(users)


def handle_line(ducker, line, mic=None):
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
    if command == "mic":
        if mic is None:
            return "err mic_unavailable 0"
        return mic.reply()
    if command == "quit":
        return None
    return "err unknown_command 0"


def serve(ducker, stdin, stdout, mic=None):
    """Answer requests until quit or EOF, then always restore audio."""
    try:
        for line in stdin:
            reply = handle_line(ducker, line, mic)
            if reply is None:
                break
            stdout.write(reply + "\n")
            stdout.flush()
    finally:
        ducker.unduck()


def main():
    core = CoreAudio()
    ducker = Ducker(core)
    mic = MicCheck(
        core,
        bolo_pids(os.environ, os.getpid(), os.getppid()),
        LibProc().parent_of,
    )

    def restore_and_exit(_signum, _frame):
        ducker.unduck()
        sys.exit(0)

    signal.signal(signal.SIGTERM, restore_and_exit)
    signal.signal(signal.SIGINT, restore_and_exit)
    serve(ducker, sys.stdin, sys.stdout, mic)


if __name__ == "__main__":
    main()
