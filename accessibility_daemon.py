#!/usr/bin/env python3
"""Long-lived accessibility helper for Bolo's Rust runtime.

One persistent process replaces the per-dictation Python spawns: the Rust
runtime used to spawn ``accessibility_trusted.py`` plus ``insert_text.py`` on
every dictation and ``accessibility_context.py`` on the scratch/rewrite paths,
paying interpreter startup plus pyobjc import twice per paste. The daemon
performs the same work in a process that is already warm, cutting the insert
stage to a pipe round-trip.

Protocol: line-delimited JSON on stdin (requests) and stdout (responses),
exactly one response line per request:

* ``{"type":"ping"}`` -> ``{"type":"pong","trusted":<bool>}``
* ``{"type":"trust_check"}`` -> ``{"type":"trust","trusted":<bool>}``
  (``"prompt": true`` also opens the System Settings pane when untrusted)
* ``{"type":"paste","text":...}``
  -> ``{"type":"paste_done","ok":<bool>,"paste_id":<int>}``
  (``"keep": true`` leaves the text on the clipboard afterwards instead of
  restoring what was there)
* ``{"type":"paste_result","paste_id":<int>}``
  -> ``{"type":"paste_result","outcome":...}``: ``pending`` while the paste
  is still open, ``unread`` when the target never read the text (it is then
  left on the clipboard), anything else when there is nothing to report.
* ``{"type":"type","text":...}`` -> ``{"type":"type_done","ok":<bool>}``,
  sent once every keystroke is posted. ``ok`` False means nothing was typed
  (the events failed to build), and the runtime falls back to the
  manual-copy popup.
* ``{"type":"select_before_caret","text":...}``
  -> ``{"type":"select_done","selected":<bool>}``
* ``{"type":"read_context"}`` -> ``{"type":"context","app":...,
  "bundle_id":...,"before_cursor":...,"selected_text":...,"writable":
  <bool>,"focused_pid":<int|null>,"char_before_cursor":<str|null>,
  "input_idle_ms":<int>}``, or ``{"type":"context","app":null}``
  when the read failed outright. ``writable`` is False when a focused
  element is not an editable target and null when no element could be read;
  the runtime treats null or an absent ``writable`` (older daemon) as
  "unknown" and keeps pasting. ``focused_pid`` names the
  process owning the focused element (used by the manual-copy fallback's
  edit-learning probe to recognize its popup) and is absent on older
  daemons.
* ``{"type":"stop"}`` -> exits 0

Unknown request types answer ``{"type":"error","message":...}`` and the loop
continues; malformed lines are skipped with no response. Stdout carries only
protocol responses, nothing else may print there. The daemon never activates
an application, so it cannot steal the paste target's focus. It exits when
its parent Rust runtime goes away (``BOLO_PARENT_PID``, mirroring hotkey.py)
or when stdin closes.

The ``paste`` reply is sent as soon as Cmd+V is posted. A background thread
then waits for the target app to read the text, plus the 350ms window from
``insert_text.py``'s ``BOLO_INSERT_RESTORE_TIMEOUT``, before it restores the
pasteboard, so the dictation critical path does not pay for either. The
outcome is logged to stderr as
``[daemon] paste restore restored|kept|unread|external_change|skipped``;
``skipped`` means a newer paste superseded the finalize and the pasteboard
was left untouched. If a newer paste arrives while a finalize is pending,
the pending finalize is cancelled and only the newest paste may restore, to
the clipboard the user had before the first of them.

Threads: the main thread only runs its run loop, because AppKit hands the
pasted text over there when the target asks for it, and a blocked loop would
hang that app. Requests are read and answered on a worker thread; pasting and
typing hop to the main thread, where the keyboard-layout API must be called.
"""

import json
import os
import sys
import threading
import warnings

from AppKit import (
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSObject,
    NSTimer,
)
from CoreFoundation import (
    CFRunLoopGetMain,
    CFRunLoopRunInMode,
    CFRunLoopStop,
    kCFRunLoopDefaultMode,
)

# This helper runs from the Xcode CLT interpreter whose executable lives
# inside Python.app, so macOS registers the process as a Dock app named
# "Python" the moment it spawns. hotkey.py suppresses the same thing; do it
# before any local module imports AppKit work so the Dock icon never shows.
NSApplication.sharedApplication().setActivationPolicy_(
    NSApplicationActivationPolicyAccessory
)

import accessibility_context
import accessibility_trusted
import insert_text
from objc import ObjCPointerWarning

warnings.filterwarnings("ignore", category=ObjCPointerWarning)

PARENT_PID = int(os.environ.get("BOLO_PARENT_PID") or "0")


def parent_is_alive():
    if PARENT_PID <= 0:
        return True
    try:
        os.kill(PARENT_PID, 0)
    except OSError:
        return False
    return True


def handle_ping(_request):
    return {"type": "pong", "trusted": accessibility_trusted.is_trusted()}


def handle_trust_check(request):
    prompt = bool(request.get("prompt"))
    return {
        "type": "trust",
        "trusted": accessibility_trusted.is_trusted(prompt=prompt),
    }


class PasteRestoreCoordinator:
    """Sequences pastes against the background restores of earlier pastes.

    ``handle_paste`` answers as soon as Cmd+V is posted, so the restore wait
    runs on a worker thread instead of the request loop. The lock makes the
    worker's ownership check plus restore atomic against the next paste's
    snapshot-plus-write, and the generation counter cancels any finalize
    that a newer paste superseded: one pending finalize may act at most, and
    only the newest paste's finalize may restore. A stale finalize must
    never restore across a snapshot it does not own.
    """

    def __init__(self):
        self._lock = threading.Lock()
        # Doubles as the paste id. Counting from the pid keeps a question
        # about a paste from before a restart from matching a newer one.
        self._generation = os.getpid() << 32
        # The paste whose text may still be on the pasteboard, and how the
        # newest one ended.
        self._open_state = None
        self._outcome = "pending"

    def begin(self, text, keep=False):
        """Run ``insert_text.start_paste`` as one lock-held section.

        ``keep`` leaves the text on the clipboard in place of the restore.
        Returns ``(generation, state)``; the generation identifies this paste
        to the finalize step. ``state`` is None when the pasteboard refused
        the write, which still cancels any pending finalize: the failed
        attempt cleared the pasteboard, so an older snapshot is stale too.
        """
        with self._lock:
            self._generation += 1
            generation = self._generation
            self._outcome = "pending"
            # An earlier paste not restored yet left its own text there, so
            # the user's clipboard is the one that paste saved.
            earlier = self._open_state
            carried = (
                earlier["snapshot"]
                if earlier is not None
                and insert_text.pasteboard_matches_state(earlier)
                else None
            )
            state = insert_text.start_paste(text, confirm=True, snapshot=carried)
            if state is not None:
                state["keep"] = keep
            self._open_state = state
        return generation, state

    def outcome(self, generation):
        """How paste ``generation`` ended, or "pending"."""
        with self._lock:
            return self._outcome if generation == self._generation else "skipped"

    def finalize(self, generation, state):
        """Wait out the restore window, then restore only while this paste
        still owns the pasteboard.

        Returns "skipped" when a newer paste superseded this one, "unread"
        when the target never read the text, "kept" when ``begin`` was asked
        to leave it on the clipboard, else the outcome from
        ``insert_text.finalize_paste`` ("restored" or "external_change").
        """
        with self._lock:
            superseded = generation != self._generation
        if superseded:
            return "skipped"

        def restore_if_still_owned(paste_state):
            # The same lock begin() holds, so a newer paste cannot interleave
            # between this ownership check and the restore write.
            with self._lock:
                if generation != self._generation or not (
                    insert_text.pasteboard_matches_state(paste_state)
                ):
                    return "skipped"
                if not paste_state["provider"].was_read.is_set():
                    insert_text.leave_on_pasteboard(paste_state, paste_state["text"])
                    return "unread"
                if paste_state["keep"]:
                    # Without the space that only joined it to earlier text.
                    insert_text.leave_on_pasteboard(
                        paste_state, paste_state["text"].strip()
                    )
                    return "kept"
                insert_text.restore_pasteboard(
                    paste_state["pasteboard"], paste_state["snapshot"]
                )
                return "restored"

        outcome = insert_text.finalize_paste(
            state, restore_decider=restore_if_still_owned
        )
        with self._lock:
            if generation == self._generation:
                self._outcome = outcome
                self._open_state = None
        return outcome


PASTE_RESTORE = PasteRestoreCoordinator()


def handle_paste(request):
    text = request.get("text")
    if not isinstance(text, str):
        return {"type": "paste_done", "ok": False}
    if not text:
        # Mirror insert_text.py: an empty payload is a successful no-op.
        return {"type": "paste_done", "ok": True}
    generation, state = PASTE_RESTORE.begin(text, keep=request.get("keep") is True)
    if state is None:
        return {"type": "paste_done", "ok": False}
    # Reply the moment Cmd+V is posted; the restore wait would otherwise sit
    # on the dictation critical path for the whole restore window.
    threading.Thread(
        target=_finalize_paste_off_loop,
        args=(generation, state),
        daemon=True,
        name=f"bolo-paste-restore-{generation}",
    ).start()
    return {"type": "paste_done", "ok": True, "paste_id": generation}


def handle_paste_result(request):
    return {
        "type": "paste_result",
        "outcome": PASTE_RESTORE.outcome(request.get("paste_id")),
    }


def _finalize_paste_off_loop(generation, state):
    """Restore wait for one paste. Logs to stderr only, never stdout."""
    try:
        outcome = PASTE_RESTORE.finalize(generation, state)
    except Exception as error:
        print(f"[daemon] paste restore failed: {error}", file=sys.stderr, flush=True)
        return
    print(f"[daemon] paste restore {outcome}", file=sys.stderr, flush=True)


def handle_type(request):
    text = request.get("text")
    if not isinstance(text, str):
        return {"type": "type_done", "ok": False}
    # Typing never touches the pasteboard, so it cannot race a pending paste
    # restore and needs no PASTE_RESTORE sequencing.
    return {"type": "type_done", "ok": bool(insert_text.type_text(text))}


def handle_select_before_caret(request):
    target = request.get("text")
    if not isinstance(target, str):
        return {"type": "select_done", "selected": False}
    element = accessibility_context.focused_element()
    if element is not None and accessibility_context.is_secure_element(element):
        accessibility_context.log_secure_refusal()
        return {"type": "select_done", "selected": False}
    selected = element is not None and (
        accessibility_context.select_text_immediately_before_caret(element, target)
    )
    return {"type": "select_done", "selected": bool(selected)}


def handle_read_context(_request):
    try:
        app_name, bundle_id = accessibility_context.frontmost_app()
        element = accessibility_context.focused_element()
        secure = element is not None and accessibility_context.is_secure_element(element)
        if secure:
            accessibility_context.log_secure_refusal()
        return {
            "type": "context",
            "app": app_name,
            "bundle_id": bundle_id,
            "before_cursor": ""
            if element is None or secure
            else accessibility_context.text_before_cursor(element),
            "selected_text": ""
            if element is None or secure
            else accessibility_context.selected_text(element),
            # Paste-target verdict: False (a real element that is not an
            # editable target, including password fields) routes the insert
            # to the manual-copy popup. None (JSON null) means no element
            # could be read, e.g. an Electron app such as OpenChamber whose
            # accessibility tree is not built yet: that is "unknown" and the
            # runtime keeps pasting. Secured elements never have their value
            # read on any path.
            "writable": None
            if element is None
            else accessibility_context.is_writable_element(element),
            # Owner of the focused element; the fallback edit-learning probe
            # pins the manual-copy popup's process through it.
            "focused_pid": accessibility_context.focused_element_pid(element),
            # Together these tell the runtime whether the caret still sits
            # right behind the last dictation.
            "char_before_cursor": None
            if element is None or secure
            else accessibility_context.char_before_cursor(element),
            "input_idle_ms": accessibility_context.input_idle_ms(),
        }
    except Exception as error:
        # The spawned helper would exit nonzero here, so signal "no context"
        # and let the caller fall back to the per-call path, which fails the
        # same way.
        print(f"[daemon] read_context failed: {error}", file=sys.stderr, flush=True)
        return {"type": "context", "app": None}


HANDLERS = {
    "ping": handle_ping,
    "trust_check": handle_trust_check,
    "paste": handle_paste,
    "paste_result": handle_paste_result,
    "type": handle_type,
    "select_before_caret": handle_select_before_caret,
    "read_context": handle_read_context,
}


# Both resolve keys through the keyboard-layout API, which is main-thread only.
MAIN_THREAD_KINDS = {"paste", "type"}


class MainThreadCall(NSObject):
    """One handler call to make on the main thread."""

    def run_(self, _argument):
        try:
            self.response = self.handler(self.request)
        except Exception as error:
            self.response = error_response(error)


def call_on_main_thread(handler, request):
    call = MainThreadCall.alloc().init()
    call.handler = handler
    call.request = request
    call.performSelectorOnMainThread_withObject_waitUntilDone_("run:", None, True)
    return call.response


def error_response(error):
    return {"type": "error", "message": f"{type(error).__name__}: {error}"}


def respond(response):
    sys.stdout.write(json.dumps(response, ensure_ascii=True) + "\n")
    sys.stdout.flush()


def serve_requests():
    """Answer requests until stdin closes, the runtime dies or asks to stop."""
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        if not parent_is_alive():
            break
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except ValueError:
            continue
        if not isinstance(request, dict):
            continue
        kind = request.get("type")
        if kind == "stop":
            break
        handler = HANDLERS.get(kind)
        if handler is None:
            respond({"type": "error", "message": f"unknown request type: {kind!r}"})
            continue
        try:
            if kind in MAIN_THREAD_KINDS:
                respond(call_on_main_thread(handler, request))
            else:
                respond(handler(request))
        except Exception as error:
            respond(error_response(error))


def main() -> int:
    finished = threading.Event()

    def serve():
        try:
            serve_requests()
        finally:
            finished.set()
            CFRunLoopStop(CFRunLoopGetMain())

    # The loop returns at once when it has nothing to wait on; an idle timer
    # keeps it asleep instead.
    NSTimer.scheduledTimerWithTimeInterval_repeats_block_(3600, True, lambda _: None)
    threading.Thread(target=serve, daemon=True, name="bolo-requests").start()
    while not finished.is_set():
        # Bounded, in case the stop lands before the loop starts.
        CFRunLoopRunInMode(kCFRunLoopDefaultMode, 5.0, False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
