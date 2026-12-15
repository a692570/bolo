#!/usr/bin/env python3
"""Native macOS hotkey monitor for Bolo."""

import json
import os
import sys
import time
import warnings

from objc import ObjCPointerWarning
from AppKit import (
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSEvent,
    NSEventMaskFlagsChanged,
    NSEventMaskKeyDown,
)
from Foundation import NSProcessInfo, NSTimer
from Quartz import (
    CGEventSourceFlagsState,
    CGEventSourceKeyState,
    kCGEventSourceStateCombinedSessionState,
)

if os.environ.get("BOLO_HOTKEY", "right_option") not in (
    "right_option",
    "left_option",
    "right_control",
    "right_shift",
    "fn",
):
    from Quartz import CGEventMaskBit, kCGEventKeyDown, kCGEventKeyUp


warnings.filterwarnings("ignore", category=ObjCPointerWarning)


NX_DEVICELALTKEYMASK = 0x00000020
NX_DEVICERALTKEYMASK = 0x00000040
NX_DEVICERCTLKEYMASK = 0x00002000
NX_DEVICERSHIFTKEYMASK = 0x00000004
NX_SECONDARYFNMASK = 0x00004000
POLL_INTERVAL = 0.02
RECHECK_INTERVAL = POLL_INTERVAL
RECHECK_REQUIRED_SAMPLES = int(os.environ.get("BOLO_HOTKEY_RECHECK_SAMPLES") or "4")
PARENT_PID = int(os.environ.get("BOLO_PARENT_PID") or "0")

HOTKEY = os.environ.get("BOLO_HOTKEY", "right_option")
ACTION = os.environ.get("BOLO_HOTKEY_ACTION", "dictation")

KEYCODE_MAP = {
    "f1": 122,
    "f2": 120,
    "f3": 99,
    "f4": 118,
    "f5": 96,
    "f6": 97,
    "f7": 98,
    "f8": 100,
    "f9": 101,
    "f10": 109,
    "f11": 103,
    "f12": 111,
    "f13": 105,
    "f14": 107,
    "f15": 113,
    "f16": 106,
    "f17": 64,
    "f18": 79,
    "f19": 80,
    "caps_lock": 57,
    "left_option": 58,
}

TARGET_KEYCODE = KEYCODE_MAP.get(HOTKEY)
USE_FLAGS_CHANGED = HOTKEY in ("left_option", "right_option", "right_control", "right_shift", "fn")
USE_KEY_EVENTS = TARGET_KEYCODE is not None and not USE_FLAGS_CHANGED

state = False
last_recheck_at = 0.0
pending_recheck_state = None
pending_recheck_count = 0
pending_since_ms = None


def emit(event, observed_ms, source):
    sys.stdout.write(json.dumps({"event": event, "observed_ms": observed_ms, "source": source}) + "\n")
    sys.stdout.flush()


def emit_post_insert_edit(action):
    sys.stdout.write(json.dumps({"event": "post_insert_edit", "action": action}) + "\n")
    sys.stdout.flush()


def key_down(event):
    key_code = int(event.keyCode())
    flags = int(event.modifierFlags())
    command_down = bool(flags & (1 << 20))
    if key_code == 51:
        emit_post_insert_edit("backspace")
    elif key_code == 0 and command_down:
        emit_post_insert_edit("cmd_a")


def is_hotkey_down():
    if USE_FLAGS_CHANGED:
        try:
            flags = CGEventSourceFlagsState(kCGEventSourceStateCombinedSessionState)
        except Exception:
            return state

        if HOTKEY == "left_option":
            return bool(flags & NX_DEVICELALTKEYMASK)
        elif HOTKEY == "right_option":
            return bool(flags & NX_DEVICERALTKEYMASK)
        elif HOTKEY == "right_control":
            return bool(flags & NX_DEVICERCTLKEYMASK)
        elif HOTKEY == "right_shift":
            return bool(flags & NX_DEVICERSHIFTKEYMASK)
        elif HOTKEY == "fn":
            return bool(flags & NX_SECONDARYFNMASK)

    if TARGET_KEYCODE is not None:
        try:
            return bool(
                CGEventSourceKeyState(
                    kCGEventSourceStateCombinedSessionState,
                    TARGET_KEYCODE,
                )
            )
        except Exception:
            return state

    return state


def set_state(next_state, event=None, observed_ms=None):
    global pending_recheck_count, pending_recheck_state, state
    if next_state == state:
        return
    state = next_state
    pending_recheck_state = None
    pending_recheck_count = 0
    # NSEvent timestamps are system uptime, not wall time. Convert only
    # the age so the runtime can include time spent waiting in both queues.
    if event is not None:
        age = NSProcessInfo.processInfo().systemUptime() - event.timestamp()
        observed_ms = time.time_ns() // 1_000_000 - max(0, int(age * 1000))
    source = "native" if event is not None else "poll"
    if ACTION == "paste_last":
        if state:
            emit("paste_last", observed_ms, source)
        return
    emit("press" if state else "release", observed_ms, source)


def recheck_os_state():
    global last_recheck_at, pending_recheck_count, pending_recheck_state, pending_since_ms
    now = time.monotonic()
    if now - last_recheck_at < RECHECK_INTERVAL:
        return
    last_recheck_at = now

    actual = is_hotkey_down()
    if actual == state:
        pending_recheck_state = None
        pending_recheck_count = 0
        return

    if pending_recheck_state != actual:
        pending_recheck_state = actual
        pending_recheck_count = 1
        pending_since_ms = time.time_ns() // 1_000_000
        return

    pending_recheck_count += 1
    if pending_recheck_count < RECHECK_REQUIRED_SAMPLES:
        return

    event = "press" if actual else "release"
    print(
        f"[hotkey] OS recheck corrected missed {event} after {pending_recheck_count} samples",
        file=sys.stderr,
        flush=True,
    )
    set_state(actual, observed_ms=pending_since_ms)


def parent_is_alive():
    if PARENT_PID <= 0:
        return True
    try:
        os.kill(PARENT_PID, 0)
    except OSError:
        return False
    return True


def raise_scheduling_priority():
    """Keep the key poll responsive when the machine is busy.

    The helper polls the keyboard every POLL_INTERVAL and needs
    RECHECK_REQUIRED_SAMPLES matching samples, so a late wake-up delays every
    press. Measured 2026-11-03 under a load average above 20: press-to-app
    went from a median of 86 ms to 206 ms (max 424 ms). Asking macOS for the
    user-interactive QoS class and opting out of App Nap keeps the poll on
    time. Best effort: a failure leaves the default scheduling.
    """
    try:
        import ctypes

        libsystem = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        qos_class_user_interactive = 0x21
        rc = libsystem.pthread_set_qos_class_self_np(qos_class_user_interactive, 0)
        if rc != 0:
            print(f"[hotkey] qos raise failed rc={rc}", file=sys.stderr, flush=True)
    except Exception as error:
        print(f"[hotkey] qos raise unavailable: {error}", file=sys.stderr, flush=True)
    try:
        from Foundation import NSProcessInfo

        # NSActivityUserInitiatedAllowingIdleSystemSleep: UserInitiated minus
        # IdleSystemSleepDisabled, so it stops App Nap without blocking sleep.
        options = 0x00FFFFFF & ~(1 << 20)
        global _activity_token
        _activity_token = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
            options, "Bolo hotkey polling"
        )
    except Exception as error:
        print(f"[hotkey] activity opt-out unavailable: {error}", file=sys.stderr, flush=True)


_activity_token = None
raise_scheduling_priority()

app = NSApplication.sharedApplication()
app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)

if USE_FLAGS_CHANGED:

    def flags_changed(event):
        if HOTKEY == "right_option":
            set_state(bool(event.modifierFlags() & NX_DEVICERALTKEYMASK), event)
        elif HOTKEY == "left_option":
            set_state(bool(event.modifierFlags() & NX_DEVICELALTKEYMASK), event)
        elif HOTKEY == "right_control":
            set_state(bool(event.modifierFlags() & NX_DEVICERCTLKEYMASK), event)
        elif HOTKEY == "right_shift":
            set_state(bool(event.modifierFlags() & NX_DEVICERSHIFTKEYMASK), event)
        elif HOTKEY == "fn":
            set_state(bool(event.modifierFlags() & NX_SECONDARYFNMASK), event)

    monitor = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
        NSEventMaskFlagsChanged,
        flags_changed,
    )
    if monitor is None:
        print("[hotkey] NSEvent monitor unavailable", file=sys.stderr, flush=True)

elif USE_KEY_EVENTS:
    NSKeyDown = 10

    key_mask = CGEventMaskBit(kCGEventKeyDown) | CGEventMaskBit(kCGEventKeyUp)

    def key_event(event):
        if event.keyCode() == TARGET_KEYCODE:
            set_state(event.type() == NSKeyDown, event)

    monitor = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
        key_mask,
        key_event,
    )
    if monitor is None:
        print("[hotkey] NSEvent monitor unavailable", file=sys.stderr, flush=True)

else:
    print(f"[hotkey] unknown hotkey: {HOTKEY}", file=sys.stderr, flush=True)
    sys.exit(1)

state = is_hotkey_down()

# Only one helper should report edits when Paste Last is configured.
if ACTION == "dictation":
    edit_monitor = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
        NSEventMaskKeyDown,
        key_down,
    )
    if edit_monitor is None:
        print("[hotkey] key-down monitor unavailable", file=sys.stderr, flush=True)

def check_parent_and_key(_timer):
    if not parent_is_alive():
        app.terminate_(None)
        return
    recheck_os_state()


# NSRunLoop by itself does not dispatch AppKit's global NSEvent monitors.
timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
    POLL_INTERVAL, True, check_parent_and_key
)
app.run()
