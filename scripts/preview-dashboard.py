#!/usr/bin/env python3
"""Render Bolo's windows offscreen and write real AppKit PNGs.

Draws every page of the main window and every setup step in light and dark
from made-up data. No window is shown, nothing takes focus, and no file,
key or clipboard is touched.

Usage: python3 scripts/preview-dashboard.py [OUT_DIR] [NAME ...]
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app_window  # noqa: E402
import bolo_ui  # noqa: E402
import dashboard_window  # noqa: E402
import overlay  # noqa: E402
import setup_window  # noqa: E402
import transcript_popup  # noqa: E402

BUILTIN = (
    "Fix punctuation and capitals. Drop filler words such as um and uh, and keep only the last "
    "version when the speaker corrects themselves. Keep their words and tone. Never add "
    "greetings, sign-offs or facts.")


def at(days, hour, minute):
    now = time.localtime()
    return int(time.mktime((now.tm_year, now.tm_mon, now.tm_mday - days, hour, minute, 0,
                            0, 0, -1)) * 1000)


def row(days, hour, minute, text, raw=None):
    return {"text": text, "raw": raw or text.lower().rstrip("."),
            "created_at_ms": at(days, hour, minute), "edited_after_insert": False}


HISTORY = [
    row(0, 16, 40, "Can we move the design review to Thursday? I need one more day on the "
        "settings page.", "um can we move the design review to tuesday no wait Thursday I need "
        "uh one more day on the settings page"),
    row(0, 15, 12, "Thanks for the quick turnaround. The numbers match what I have, so go ahead "
        "and send it."),
    row(0, 11, 25, "Pick up the package from the front desk before six."),
    row(1, 18, 2, "The build passes on my machine but fails on the runner, and the only "
        "difference is the Python version."),
    row(1, 9, 31, "Running ten minutes late, start without me."),
]
FAILED = [{"id": str(at(0, 14, 5)), "created_at_ms": at(0, 14, 5), "duration_ms": 14200,
           "reason": "Bolo could not reach the speech service.", "retrying": False}]
PROFILES = [
    {"key": "default", "label": "Default", "builtin": BUILTIN, "apps": []},
    {"key": "email", "label": "Email", "builtin": BUILTIN, "override": BUILTIN + " Two short "
     "paragraphs at most.", "apps": [
         {"id": "com.apple.mail", "name": "Mail", "builtin": True},
         {"id": "com.example.superhuman", "name": "Superhuman"}]},
    {"key": "chat", "label": "Chat", "builtin": BUILTIN, "apps": []},
    {"key": "notes", "label": "Notes", "builtin": BUILTIN, "apps": []},
]
TIMINGS = [{"generation": i, "released_ms": at(0, 16, 40) - i * 900000, "outcome": outcome,
            "recording_ms": 6000, "audio_ms": 40, "stt_ms": 420 + 30 * i, "cleanup_ms": 50,
            "insert_ms": 90, "total_ms": 600 + 30 * i, "route": "stream",
            "background": "none", "background_ms": None} for i, outcome in enumerate(
                ["inserted"] * 4 + ["stt_failed", "inserted", "cancelled"])]


def facts(**changes):
    value = {
        "version": "1.10.4", "hotkey": "right_option", "microphone": "default",
        "microphones": ["MacBook Pro Microphone"], "cleanup_mode": "auto", "language": "en-US",
        "phase": "idle", "key_present": True, "accessibility_state": "ok",
        "history": HISTORY, "failed_audio": FAILED, "diagnostics": TIMINGS,
        "usage": {"dictations": 1284, "words": 41902, "started_at_ms": at(80, 9, 0)},
        "learning": {"file": "", "confirmations": 2, "pairs": [
            {"misheard": "bow low", "corrected": "Bolo", "active": False, "count": 1},
            {"misheard": "tell nix", "corrected": "Telnyx", "active": True, "count": 4},
            {"misheard": "pie objc", "corrected": "PyObjC", "active": True, "count": 2}]},
        "taught": [{"kind": "alias", "heard": "jason", "write": "JSON"},
                   {"kind": "term", "heard": "", "write": "Devanagari"}],
        "prompts": {"file": "", "cap": 2048, "profiles": PROFILES},
        "offline_models": [{"id": "english", "state": "missing"},
                           {"id": "multilingual", "state": "missing"}],
    }
    value.update(changes)
    return value


def main_window(page="dictations", then=None, **changes):
    def build(dark):
        ui = dashboard_window.build_dashboard_ui(
            {"mode": "dashboard", "dashboard": facts(**changes)}, preview=True, dark=dark)
        view = ui["dashboard"]
        view.installed = lambda bundle: True
        view.show(page)
        if then:
            then(view)
        return ui
    return build


def setup(screen, then=None, **changes):
    def build(dark):
        wizard = {"key_missing": True, "accessibility_state": "warn", "microphones": 1,
                  "hotkey": "right_option", "activate": False}
        wizard.update(changes)
        ui = setup_window.build_setup_ui(
            {"mode": "onboarding", "screen": screen, "wizard": wizard}, preview=True, dark=dark)
        if then:
            then(ui["setup"])
        return ui
    return build


def practised(view):
    view.practice_text = "Meeting moved to three. See you there."
    view.parts.pop("practice")
    view.practice_done()


def pill(phase, text="", level=0.0):
    def build(dark):
        return overlay.run_overlay(preview={"phase": phase, "text": text, "level": level})
    return build


def saved_pill(expanded):
    def build(dark):
        ui = transcript_popup.run_popup(HISTORY[0]["text"], preview=True)
        if expanded:
            ui["expand"]()
        return ui
    return build


LONG = row(0, 17, 0, "We should agree on the priorities first, then decide who owns each task. "
           "Send the notes before the meeting so everyone has time to read them. " * 6)
SHOTS = {
    "dictations": main_window(then=lambda v: v.select("t%d" % HISTORY[0]["created_at_ms"])),
    "dictations-raw": main_window(then=lambda v: (
        v.select("t%d" % HISTORY[0]["created_at_ms"]), v.show_version(True))),
    "dictations-failed": main_window(then=lambda v: v.select("f" + FAILED[0]["id"])),
    "dictations-live": main_window(phase="dictating"),
    "dictations-long": main_window(history=[LONG] + HISTORY),
    "first-run": main_window(history=[], failed_audio=[]),
    "words": main_window("words"),
    "styles": main_window("styles", lambda v: (
        v.show_style("email"), v.note("styles", dashboard_window.SAVED_LINE),
        v._style_footer())),
    "settings": main_window("settings"),
    "settings-trouble": main_window(
        "settings", lambda v: v.toggle_capture(), key_present=False, accessibility_state="warn",
        update={"version": "1.11.0", "url": ""},
        offline_models=[{"id": "english", "state": "ready"},
                        {"id": "multilingual", "state": "missing"}]),
    "speed": main_window("speed"),
    "setup-1-key": setup("connect_speech"),
    "setup-2-microphone": setup("microphone"),
    "setup-3-permission": setup("accessibility"),
    "setup-4-practice": setup("practice"),
    "setup-4-practice-done": setup("practice", practised),
    "setup-5-ready": setup("ready"),
    "pill-1-talking": pill("dictating", "move the design review to Thursday", 1.0),
    "pill-2-quiet": pill("dictating"),
    "pill-3-working": pill("thinking"),
    "pill-4-typed": pill("copied"),
    "pill-5-saved": saved_pill(False),
    "pill-5-saved-open": saved_pill(True),
    "pill-6-failed": pill("error"),
    "pill-7-cancelled": pill("cancelled_saved"),
}


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "outputs/window-previews"
    names = sys.argv[2:] or list(SHOTS)
    os.makedirs(out, exist_ok=True)
    for name in names:
        for dark in (False, True):
            app_window.reset_state()
            ui = SHOTS[name](dark)
            path = os.path.join(out, name + ("-dark" if dark else "") + ".png")
            bolo_ui.png(ui["content"], path)
            ui["window"].close()
    print("wrote {0} pictures to {1}".format(2 * len(names), out))
