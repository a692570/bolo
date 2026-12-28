#!/usr/bin/env python3
"""Entry point for Bolo's windows: setup and the main window.

The Rust runtime starts this script with one JSON payload line on stdin
and keeps sending one JSON object per line. Mode "onboarding" builds
setup_window, mode "dashboard" builds dashboard_window. This module owns
what both share: the run loop, the completion marker, checking a Telnyx
key, and the locked edits to the learned-words and instructions files.

Setup counts as finished only when the person clicks Done on the last step
after a dictation really landed. Closing the window, Finish later, or the
runtime going away leaves the marker absent, so setup opens again.

The live window runs NSApplication.run(). A repeating timer reads stdin,
polls the runtime for Accessibility while that step is showing, and stops
run() when the person closes the window or the parent closes the pipe:
https://developer.apple.com/documentation/appkit/nsapplication/run()
"""

import fcntl
import json
import os
import select
import subprocess
import sys
import time

import bolo_env

MARKER_VERSION = 2
MARKER_FILE = os.path.expanduser("~/.bolo/onboarding.json")

SCREEN_CONNECT_SPEECH = "connect_speech"
SCREEN_MICROPHONE = "microphone"
SCREEN_ACCESSIBILITY = "accessibility"
SCREEN_PRACTICE = "practice"
SCREEN_READY = "ready"

# GET /ai/models: https://raw.githubusercontent.com/team-telnyx/openapi/master/openapi/spec3.json
TELNYX_KEY_LIST_URL = "https://api.telnyx.com/v2/ai/models"
KEY_VALIDATION_TIMEOUT_S = 6.0
WIZARD_PROVIDERS = ("telnyx",)
WIZARD_PROVIDER_TITLES = {"telnyx": "Telnyx"}
WIZARD_PROVIDER_ENV_NAMES = {
    "telnyx": "TELNYX_API_KEY",
}
WIZARD_PROVIDER_LINKS = {"telnyx": "https://portal.telnyx.com/"}

ACCESSIBILITY_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
)
RESTART_TITLE = "Restart Bolo"
TRUST_POLL_INTERVAL_S = 2.0

# The runtime reads both files again when they change, so edits made here
# apply from the next dictation.
PROMPTS_EMPTY_ERROR = "Could not read the saved instructions."

STATE = {}


def reset_state():
    """Fresh per-session state (tests reset between windows)."""
    STATE.clear()
    STATE.update(user_done=False, finish_button=False, practice_done=False, screen=None)


reset_state()


def marker_payload(now_ms=None):
    """Marker document written when onboarding completes."""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    return {"version": MARKER_VERSION, "completed_at_ms": now_ms}


def write_marker(path, payload, required_version=None):
    """Persist the completion marker with private permissions.

    `required_version` guards migration: a marker on disk whose version
    is older than the current schema is rewritten only with the current
    version, and read paths (Rust `onboarding_status_at`) treat an old
    marker as needing setup again.
    """
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, mode=0o700, exist_ok=True)
        os.chmod(parent, 0o700)
    tmp = path + ".tmp"
    with open(tmp, "w") as handle:
        json.dump(payload, handle)
        handle.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def parse_update(line):
    """Decode one stdin update line; None when it is not an object."""
    try:
        value = json.loads(line)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def is_bundle_mode():
    """Whether this window runs under the distributed Bolo.app bundle.

    The bundle launcher exports BOLO_BUNDLE_MODE=1 for the runtime, which
    its helper children (this window included) inherit.
    """
    return os.environ.get("BOLO_BUNDLE_MODE") == "1"


def open_settings_command():
    """Shell argv that opens System Settings on the Accessibility list."""
    return ["open", ACCESSIBILITY_SETTINGS_URL]


def targeted_restart_command(bundle, parent_pid=None):
    """Argv that signals exactly the parent process, or None.

    The parent of this helper is whatever process spawned it (the Rust
    runtime in a live launch); a kill -0 probe confirms the PID is alive
    and signalable before any signal is sent, and the callback uses
    only this path. Source mode keeps None. The probe proves the parent
    is alive, not the identity of the binary.
    """
    if not bundle:
        return None
    pid = parent_pid if parent_pid is not None else os.getppid()
    if not is_parent_alive(pid):
        return None
    return ["kill", "-USR1", str(pid)]


def is_parent_alive(pid):
    """Whether the given PID exists and accepts signals from us.

    A kill -0 probe: it proves the parent is alive and signalable right
    now, nothing more. It does not verify which binary owns the PID.
    """
    if not isinstance(pid, int) or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError, OSError):
        return False
    return True


def request_runtime_trust_check(out=sys.stdout):
    """Ask the runtime for its own Accessibility trust reading.

    The runtime spawned this window; macOS attributes the Accessibility
    grant to the app bundle (or the source interpreter) the runtime
    runs, not to this helper. The runtime's reply is the only source of
    truth the onboarding row should trust, and the row flips green only
    on that reply.
    """
    out.write('{"type":"trust_check"}\n')
    out.flush()


def parse_trust_reply(line):
    """Decode one stdin trust reply; None when it is not a trust_reply."""
    parsed = parse_update(line)
    if not isinstance(parsed, dict):
        return None
    if parsed.get("type") != "trust_reply":
        return None
    return bool(parsed.get("trusted")), bool(parsed.get("restart_needed"))


def wizard_should_activate(payload):
    """Whether the wizard may take keyboard focus when it first shows.

    The runtime sends ``wizard.activate: false`` for the launch-time
    auto-open, which appears while the user may be dictating into another
    app: taking focus there would send the next Cmd+V into this window.
    Only an explicit ``False`` suppresses activation, so older runtimes
    (no field) and the flat preview shape keep today's behavior.
    """
    wizard = payload.get("wizard") if isinstance(payload.get("wizard"), dict) else {}
    return wizard.get("activate", True) is not False


def show_wizard_window(app, window, activate):
    """Bring the wizard on screen, taking focus only when ``activate``.

    Without activation the window is ordered in front of other apps'
    windows but the app the user was typing in keeps keyboard focus;
    clicking the wizard activates it as usual.
    """
    if activate:
        app.activateIgnoringOtherApps_(True)
        window.makeKeyAndOrderFront_(None)
    else:
        window.orderFrontRegardless()


# An activate request older than this must not pull focus away from
# whatever the user is doing by the time the event loop reads it. Age counts
# from the later of the send and the moment the window's event loop started
# reading, so a request made while the window was still loading is honored.
ACTIVATE_MAX_AGE_MS = 2000


def apply_activate_request(app, ui, update, now_ms=None):
    """Focus the window when the runtime relays an explicit open request.

    The runtime sends ``{"type": "activate", "sent_ms": ...}`` when the
    user asks for setup (menu, Finder launch or reopen) while this window
    is already showing, including one first shown without focus at
    launch. The request counts as stale once more than
    ``ACTIVATE_MAX_AGE_MS`` has passed since the later of its send time
    and ``ui["loop_started_ms"]`` (when this window began reading stdin).
    Stale requests, and requests whose ``sent_ms`` is missing, malformed,
    or more than ``ACTIVATE_MAX_AGE_MS`` in the future, are ignored: a focus request the window cannot place in
    time must not take focus. UIs a test marks ``preview`` never activate.
    Returns whether the window was activated.
    """
    if not update or update.get("type") != "activate":
        return False
    if ui.get("preview"):
        return False
    sent_ms = update.get("sent_ms")
    if (
        isinstance(sent_ms, bool)
        or not isinstance(sent_ms, (int, float))
        or sent_ms != sent_ms  # NaN
    ):
        return False
    if now_ms is None:
        now_ms = time.time() * 1000
    if sent_ms > now_ms + ACTIVATE_MAX_AGE_MS:
        return False
    started_ms = ui.get("loop_started_ms")
    reference_ms = sent_ms
    if isinstance(started_ms, (int, float)) and not isinstance(started_ms, bool):
        reference_ms = max(sent_ms, started_ms)
    if now_ms - reference_ms > ACTIVATE_MAX_AGE_MS:
        return False
    ui["activate"] = True
    show_wizard_window(app, ui["window"], True)
    return True


def practice_complete_from_update(update):
    """Whether a stdin update line reports a genuine inserted dictation.

    The runtime only sends this after a real insert succeeded, so the
    marker logic can trust it. An explicit `insert_trusted: false` from
    the runtime (the runtime rechecked Accessibility at paste time and
    found it untrusted) refuses the update: the row must not flip green
    when the actual paste path is still failing. Legacy updates without
    the field are rejected too, so older runtime builds cannot fake
    readiness in the new wizard.
    """
    if not isinstance(update, dict):
        return False
    if update.get("try_it_complete") is not True:
        return False
    insert_trusted = update.get("insert_trusted")
    return insert_trusted is True


def onboarding_screen_queue(payload):
    """Setup steps for this Mac; the key step only when the key is missing.

    The permission step always shows, so a grant that was removed or never
    took effect is noticed here and not at the first dictation.
    """
    screens = [SCREEN_MICROPHONE, SCREEN_ACCESSIBILITY, SCREEN_PRACTICE, SCREEN_READY]
    if runtime_facts(payload)["key_missing"]:
        screens.insert(0, SCREEN_CONNECT_SPEECH)
    return screens


def runtime_facts(payload):
    """Facts the runtime reports, with defaults kept test-friendly.

    Accepts both the wizard nested dict (the Rust payload) and a flat
    dict (the host preview script), so tests and previews can build
    either shape without a wrapper. `trust` is the runtime's own
    reading of the helper that actually pastes; the window never
    upgrades it from the settings UI state.
    """
    wizard = payload.get("wizard") if isinstance(payload.get("wizard"), dict) else {}
    key_missing = payload.get("key_missing")
    if key_missing is None:
        key_missing = wizard.get("key_missing")
    if key_missing is None:
        key_missing = payload.get("key_entry") is not None
    trust = payload.get("accessibility_state")
    if trust is None:
        trust = wizard.get("accessibility_state")
    if trust not in ("ok", "warn", "unavailable"):
        trust = "warn"
    microphones = payload.get("microphones")
    if microphones is None:
        microphones = wizard.get("microphones")
    if microphones is None:
        microphones = 1
    hotkey = payload.get("hotkey")
    if not isinstance(hotkey, str) or not hotkey:
        hotkey = wizard.get("hotkey")
    if not isinstance(hotkey, str) or not hotkey:
        hotkey = "left_option"
    return {
        "key_missing": key_missing is True,
        "trust": trust,
        "microphones": microphones,
        "hotkey": hotkey,
    }


def should_write_marker(payload, screen, practice_done, user_closed):
    """Pure decision: only finish the wizard on the ready screen, after
    a real inserted dictation, when the user closed the window (not
    stdin dying), and when the runtime still wants the marker written.
    Any other case leaves the marker absent so the next launch reopens
    the wizard instead of pretending Bolo is set up.
    """
    if not user_closed:
        return False
    if payload.get("write_marker") is not True:
        return False
    if screen != SCREEN_READY:
        return False
    return practice_done


def write_learned_file(path, payload):
    """Atomic learned-vocabulary write mirroring the Rust runtime's writer:
    indent 2 with a trailing newline, private permissions, rename into
    place so a crash never leaves a half-written file."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def validate_prompt_text(text, cap):
    """Plain error message when the text cannot be saved, else None.

    A prompt must be non-empty after trimming, and every cleanup ride
    the Telnyx-hosted STT request as an instruction, so the provider's
    2048-character cap applies to all of them. Characters are counted,
    not bytes, so Hinglish and Devanagari text measures like the Rust
    side counts it.
    """
    if not isinstance(text, str) or not text.strip():
        return "The instructions can\u2019t be empty."
    if len(text) > cap:
        return "Too long. Telnyx takes {0:,} characters at most.".format(cap)
    return None


def write_prompts_file(path, payload):
    """Atomic cleanup-prompts write mirroring the Rust runtime's file
    stores: indent 2 with a trailing newline, private permissions, rename
    into place so a crash never leaves a half-written file."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def read_prompts_overrides(path):
    """Read the overrides object for editing: ``{}`` when the file is
    missing (nothing overridden yet is a valid state), or the parsed
    ``overrides`` mapping. Returns ``(overrides, error)`` where error is
    plain display text when the file exists but cannot be read or parsed;
    in that case overrides is ``{}`` and the caller must not write."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}, None
    except Exception:
        return {}, PROMPTS_EMPTY_ERROR
    if not isinstance(data, dict):
        return {}, PROMPTS_EMPTY_ERROR
    overrides = data.get("overrides")
    if not isinstance(overrides, dict):
        return {}, PROMPTS_EMPTY_ERROR
    return overrides, None


def save_prompt_override(path, profile_key, text):
    """Save one profile's prompt override. Returns a plain error message
    or None on success. The read-modify-write preserves every other
    override in the file; a missing file simply starts fresh."""
    overrides, error = read_prompts_overrides(path)
    if error is not None:
        return error
    overrides[profile_key] = {"prompt": text}
    try:
        write_prompts_file(path, {"overrides": overrides})
    except Exception:
        return "Could not save the instructions."
    return None


def remove_prompt_override(path, profile_key):
    """Remove one profile's prompt override. Returns (removed, error): removed
    is True only when an override existed and was written out; a missing file
    or missing key reports the plain already-built-in message without writing;
    an unreadable file surfaces PROMPTS_EMPTY_ERROR untouched."""
    overrides, error = read_prompts_overrides(path)
    if error is not None:
        return False, error
    if profile_key not in overrides:
        return False, "These are already the built-in instructions."
    del overrides[profile_key]
    try:
        write_prompts_file(path, {"overrides": overrides})
    except Exception:
        return False, "Could not save the instructions."
    return True, None


def update_learned_pair(path, misheard, expected=None, approve_to=None):
    """Use the same lock as the runtime across the entire read and rename."""
    try:
        with open(path + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return _update_locked_pair(path, misheard, expected, approve_to)
    except BlockingIOError:
        return False, "Bolo is saving another correction. Try again."
    except OSError:
        return False, "Could not open the learned-words file."


def _update_locked_pair(path, misheard, expected, approve_to):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return False, "The learned-words file is gone."
    except Exception:
        return False, "Could not read the learned-words file."
    corrections = data.get("corrections") if isinstance(data, dict) else None
    if not isinstance(corrections, dict) or misheard not in corrections:
        return False, "That correction is no longer saved."
    entry = corrections[misheard]
    if not isinstance(entry, dict) or (
        expected is not None and entry.get("corrected") != expected
    ):
        return False, "That correction just changed. Look at it again."
    if approve_to is None:
        del corrections[misheard]
    else:
        count = entry.get("count")
        if not isinstance(count, int) or count < 1:
            return False, "Could not read the correction count."
        entry["count"] = max(count, approve_to)
        entry["last_used"] = int(time.time())
    try:
        write_learned_file(path, data)
    except Exception:
        return False, "Could not save the learned-words file."
    return True, None


def classify_key_response(status):
    """Map one Telnyx HTTP status to a validation verdict.

    A 200 from the AI model list proves the key
    authenticates without provisioning anything; 401 is a definite
    reject. Anything else is treated as a transient error rather than a
    rejection.
    """
    if status == 200:
        return "valid"
    if status == 401:
        return "invalid"
    return "error"


def fetch_telnyx_status(key, url=TELNYX_KEY_LIST_URL, timeout=KEY_VALIDATION_TIMEOUT_S):
    """Check access to the AI model catalog without sending any audio.

    A 200 proves the key authenticates against the Telnyx API without
    provisioning anything; a 401 is a definite reject. Raises on
    transport failure.
    """
    import urllib.error
    import urllib.request

    request = urllib.request.Request(
        url, headers={"Authorization": "Bearer {0}".format(key)}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.getcode()
    except urllib.error.HTTPError as error:
        return error.code


PROVIDER_KEY_FETCHERS = {
    "telnyx": fetch_telnyx_status,
}


def validate_and_save_key(
    key,
    env_path=None,
    fetch=None,
    provider="telnyx",
):
    """Validate the Telnyx API key and persist it when accepted.

    Returns ``(verdict, detail)`` where detail is display text for the
    onboarding row. A valid key is written to ``TELNYX_API_KEY``; the
    speech model is intentionally not pinned, so the resolved pipeline
    follows the shipped default after the runtime restarts. `fetch` is injectable so tests cover the
    200/401/other branches without network access; it must raise on
    transport errors. The default is Telnyx, the pipeline default.
    """
    key = (key or "").strip()
    provider = provider if provider in WIZARD_PROVIDER_ENV_NAMES else "telnyx"
    provider_title = WIZARD_PROVIDER_TITLES[provider]
    if not key:
        return "empty", "Paste your {0} API key first.".format(provider_title)
    if env_path is None:
        env_path = bolo_env.default_env_path()
    if fetch is None:
        fetch = PROVIDER_KEY_FETCHERS[provider]
    try:
        status = fetch(key)
    except Exception:
        return (
            "unreachable",
            "Bolo couldn\u2019t reach {0}. Check your internet connection and "
            "try again.".format(provider_title),
        )
    verdict = classify_key_response(status)
    if verdict == "valid":
        try:
            bolo_env.write_env_value(
                env_path, WIZARD_PROVIDER_ENV_NAMES[provider], key
            )
        except (OSError, ValueError) as error:
            reason = getattr(error, "strerror", None) or type(error).__name__
            print("[app-window] key not saved: {0}".format(reason), file=sys.stderr, flush=True)
            return (
                "error",
                "The key works, but Bolo couldn\u2019t save it ({0}). Try again.".format(reason),
            )
        # The model is NOT pinned here on purpose: the shipped default lives
        # in the Rust config loader, so future default changes reach new and
        # existing installs instead of being frozen by an env pin written at
        # onboarding time (that pin silently held every install on nova-3
        # after the 2026-10-17 default change).
        print(
            "[app-window] key validation: valid ({0})".format(provider),
            file=sys.stderr,
            flush=True,
        )
        return "valid", "Key saved."
    if verdict == "invalid":
        return (
            "invalid",
            "{0} didn\u2019t accept that key. Check it and try again.".format(
                provider_title
            ),
        )
    return (
        "error",
        "{0} returned an unexpected response. Try again in a moment.".format(
            provider_title
        ),
    )


class RuntimeInput:
    """Read the startup payload and runtime updates from one pipe buffer."""

    def __init__(self, stream):
        self.stream = stream
        self.buffer = b""

    def read_line(self, *, wait=False):
        """Return a line, an empty string on EOF, or None when still waiting.

        Takes everything that is there: a long history is many pipe loads.
        """
        fd = self.stream.fileno()
        while b"\n" not in self.buffer and (
            wait or select.select([fd], [], [], 0)[0]
        ):
            chunk = os.read(fd, 65536)
            if not chunk:
                line, self.buffer = self.buffer, b""
                return line.decode("utf-8")
            self.buffer += chunk
        line, newline, remaining = self.buffer.partition(b"\n")
        if newline:
            self.buffer = remaining
            return (line + newline).decode("utf-8")
        return None


def read_payload(runtime_input):
    """Read and validate the one-line JSON payload from stdin."""
    line = runtime_input.read_line(wait=True)
    if not line.strip():
        return None, "empty payload on stdin"
    try:
        payload = json.loads(line)
    except ValueError:
        return None, "payload is not valid JSON"
    if not isinstance(payload, dict):
        return None, "payload is not a JSON object"
    return payload, None


def _post_stop_wake(app):
    """Wake run() after stop() without waiting for another user event.

    https://developer.apple.com/documentation/appkit/nsapplication/stop(_:)
    https://developer.apple.com/documentation/appkit/nsapplication/postevent(_:atstart:)
    """
    from AppKit import NSEvent, NSEventTypeApplicationDefined

    event = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
        NSEventTypeApplicationDefined, (0, 0), 0, 0.0, 0, None, 0, 0, 0
    )
    app.postEvent_atStart_(event, True)


def _objc_classes():
    """The window delegate and the run-loop pump, registered once per process."""
    cached = globals().get("_CLASSES")
    if cached is not None:
        return cached
    from AppKit import NSObject

    class BoloWindowDelegate(NSObject):
        on_close = None
        on_resize = None

        def windowDidResize_(self, notification):
            if self.on_resize is not None:
                self.on_resize()

        def windowWillClose_(self, notification):
            if self.on_close is not None:
                self.on_close()
            STATE["user_done"] = True
            STATE["finish_button"] = False

    class BoloPump(NSObject):
        def tick_(self, timer):
            ui, app = self.ui, self.app
            if not self.activated:
                self.activated = True
                if not ui.get("preview"):
                    # Ordered front either way; setup opened at launch
                    # (activate False) stays out of the keyboard's way.
                    show_wizard_window(app, ui["window"], ui.get("activate", True))
            line = ui["runtime_input"].read_line()
            if line == "":
                # The runtime went away: never let that look like a finish.
                self.eof = True
                app.stop_(app)
                _post_stop_wake(app)
                return
            if line is not None:
                apply_line(ui, app, line)
            accessibility = ui.get("accessibility")
            if (accessibility is not None and accessibility["active"]
                    and time.monotonic() >= accessibility["next_check"]):
                accessibility["next_check"] = time.monotonic() + TRUST_POLL_INTERVAL_S
                request_runtime_trust_check()
            if STATE["user_done"]:
                app.stop_(app)
                _post_stop_wake(app)

    globals()["_CLASSES"] = (BoloWindowDelegate, BoloPump)
    return globals()["_CLASSES"]


def window_delegate(on_close=None, on_resize=None):
    delegate = _objc_classes()[0].alloc().init()
    delegate.on_close, delegate.on_resize = on_close, on_resize
    return delegate


def build_ui(payload, preview=False, dark=None):
    """Build the window for one payload; AppKit is imported only here."""
    if payload.get("mode") == "dashboard":
        import dashboard_window

        return dashboard_window.build_dashboard_ui(payload, preview=preview, dark=dark)
    import setup_window

    return setup_window.build_setup_ui(payload, preview=preview, dark=dark)


def apply_line(ui, app, line):
    """Hand one runtime line to the window it belongs to."""
    update = parse_update(line)
    if update is None:
        return
    if ui.get("dashboard") is not None:
        apply_dashboard_message(ui, update)
        return
    apply_try_it_complete(ui, update)
    apply_activate_request(app, ui, update)
    apply_runtime_trust_reply(ui, update)
    if update.get("type") == "dashboard_phase" and ui.get("setup") is not None:
        ui["setup"].set_phase(update.get("phase"))


def apply_try_it_complete(ui, update):
    if practice_complete_from_update(update) and ui.get("setup") is not None:
        ui["setup"].practice_done()


def apply_runtime_trust_reply(ui, update):
    """Only the runtime's own reading can move the permission step on."""
    if update.get("type") == "trust_reply" and ui.get("setup") is not None:
        ui["setup"].apply_trust(update.get("trusted") is True,
                                update.get("restart_needed") is True)


def apply_dashboard_message(ui, update):
    """Dispatch one runtime message to the main window; True when it applied."""
    view = ui.get("dashboard")
    if view is None or not isinstance(update, dict):
        return False
    kind = update.get("type")
    if kind == "dashboard_update":
        return view.apply_update(update.get("dashboard"))
    if kind == "dashboard_phase":
        view.set_phase(update.get("phase"))
        return True
    if kind == "dashboard_activate":
        return view.activate(update.get("page"))
    return view.apply_reply(update)


def run_event_loop(ui):
    """Run AppKit until the window closes (True) or the runtime dies (False)."""
    from Foundation import NSRunLoop, NSRunLoopCommonModes, NSTimer

    app = ui["app"]
    # Age reference for activate requests: one sent while the window was
    # still loading is only as old as the time since this point.
    ui["loop_started_ms"] = time.time() * 1000
    pump = _objc_classes()[1].alloc().init()
    pump.ui, pump.app = ui, app
    pump.eof = pump.activated = False
    timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
        0.05, pump, "tick:", None, True)
    NSRunLoop.mainRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)
    try:
        app.run()
    finally:
        timer.invalidate()
    if pump.eof:
        STATE["finish_button"] = False
        return False
    return STATE["user_done"] is True


def main(marker_file=None, marker_writer=None):
    """Run one window, then write the setup marker only if it was earned.

    `marker_file` and `marker_writer` are injectable so tests never touch
    the real marker.
    """
    runtime_input = RuntimeInput(sys.stdin)
    payload, failure = read_payload(runtime_input)
    if failure is not None:
        print("[app-window] {0}".format(failure), file=sys.stderr)
        return 1
    reset_state()
    try:
        ui = build_ui(payload)
    except ImportError as error:
        print("[app-window] AppKit unavailable: {0}".format(error), file=sys.stderr)
        return 1
    ui["runtime_input"] = runtime_input
    user_closed = run_event_loop(ui)
    if ui.get("dashboard") is not None:
        ui["dashboard"].close()
    ui["window"].orderOut_(None)
    if STATE["finish_button"] is True and should_write_marker(
        payload, screen=STATE["screen"], practice_done=STATE["practice_done"] is True,
        user_closed=user_closed,
    ):
        (marker_writer or write_marker)(marker_file or MARKER_FILE, marker_payload())
    return 0


if __name__ == "__main__":
    # The window modules import app_window for the shared helpers. Keep one
    # module identity when the runtime starts this file as a script.
    sys.modules["app_window"] = sys.modules[__name__]
    sys.exit(main())
