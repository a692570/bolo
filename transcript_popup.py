#!/usr/bin/env python3
"""The "Saved in Dictations" pill, shown when Bolo could not type.

There was no text field to type into, or the paste failed. The text is
already on the clipboard and in Dictations; this pill says so and offers
Copy. Clicking the words opens them for editing, so a misheard word can be
fixed before it is copied, and Bolo learns from that edit the same way it
does in any other text field.

The panel takes keyboard focus only on an explicit click. It closes on Copy,
on a click anywhere else, on Escape while it has focus, when the runtime
closes the pipe, and after LIFETIME_SECONDS.

Protocol: one {"text": ...} line on stdin; {"type": "copy_used", "text": ...}
on stdout when Copy is clicked, with the text as it reads then. An empty
transcript answers {"type": "empty_dismissed"} and shows nothing.
"""

import json
import os
import select
import sys
import time

import bolo_brand
from overlay import (
    HEIGHT, LEFT, LIP, RADIUS, WINDOW_HEIGHT, active_screen, flat, floating_panel, frame_contains,
    pill_origin,
)

TITLE_TEXT = "Saved in Dictations"
OPEN_WIDTH = 460
TEXT_HEIGHTS = (40, 130)
LIFETIME_SECONDS = 90.0
# addGlobalMonitorForEventsMatchingMask_ takes a mask (1 << 1), not the event
# type (1). The type constant watched the wrong events (issue #33).
LEFT_MOUSE_DOWN_MASK = 1 << 1
KEY_ESCAPE = 53


def copy_reply(text):
    return json.dumps({"type": "copy_used", "text": text})


def parse_payload(line):
    """Turn the first stdin line into display text; damage means empty."""
    try:
        payload = json.loads(line)
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("text") or "")


def _panel_class():
    """A borderless panel refuses keyboard focus unless told otherwise.

    Nothing asks for it until the person clicks the words.
    """
    cached = globals().get("_PANEL")
    if cached is not None:
        return cached
    from AppKit import NSPanel

    class BoloTranscriptPanel(NSPanel):
        def canBecomeKeyWindow(self):
            return True

    globals()["_PANEL"] = BoloTranscriptPanel
    return BoloTranscriptPanel


def run_popup(transcript, preview=False):
    """Show the pill and run until it closes.

    `preview=True` builds the same window without showing it, for pictures
    and tests.
    """
    import AppKit

    import bolo_ui as ui

    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    app.finishLaunching()
    colors = bolo_brand.DARK
    white = (1.0, 1.0, 1.0)
    face, lip = bolo_brand.LIGHT["key"], bolo_brand.LIGHT["key_lip"]
    screen = active_screen(follow_mouse=not preview)

    title = ui.styled(TITLE_TEXT, bolo_brand.display_font(20, 560, 100), white)
    title_w, title_h = ui.text_size(title)
    copy_look = ui.make_look(face=white, ink=bolo_brand.LIGHT["ink"], radius=9.0,
                             font=bolo_brand.display_font(16, 560, 100), nudge=1.0)
    copy_w = ui.text_size(ui.styled("Copy", copy_look["font"], copy_look["ink"]))[0] + 27
    closed_w = LEFT + title_w + 14 + copy_w + 12

    window = floating_panel(_panel_class(), (0, 0, closed_w, WINDOW_HEIGHT))
    content = ui.BoloView.alloc().initWithFrame_(ui.NSMakeRect(0, 0, closed_w, WINDOW_HEIGHT))
    content.face, content.lip, content.depth, content.radius = face, lip, LIP, RADIUS
    window.setContentView_(content)
    state = {"open": True, "expanded": False}

    needed = ui.text_size(ui.styled(transcript, ui.system_font(15), white),
                          OPEN_WIDTH - 2 * LEFT)[1] + 4
    text_h = max(TEXT_HEIGHTS[0], min(TEXT_HEIGHTS[1], needed))
    scroll, body = ui.text_area(content, (LEFT, HEIGHT - 2, OPEN_WIDTH - 2 * LEFT, text_h))
    body.setRichText_(False)
    body.setUsesFontPanel_(False)
    body.setAllowsUndo_(True)
    for off in ("setAutomaticQuoteSubstitutionEnabled_", "setAutomaticDashSubstitutionEnabled_",
                "setAutomaticTextReplacementEnabled_", "setAutomaticSpellingCorrectionEnabled_"):
        getattr(body, off)(False)
    body.setFont_(ui.system_font(15))
    body.setTextColor_(ui.color(colors["ink"]))
    body.setInsertionPointColor_(ui.color(colors["ink"]))
    body.setString_(transcript)
    body.setAccessibilityLabel_("Your dictation")
    scroll.setHidden_(True)

    def close(used_copy=False):
        if not state["open"]:
            return
        state["open"] = False
        if used_copy:
            # The words as they read now, so a fix made here is what lands
            # on the clipboard.
            sys.stdout.write(copy_reply(str(body.string())) + "\n")
            sys.stdout.flush()
        window.orderOut_(None)
        os._exit(0)

    def layout():
        open_height = WINDOW_HEIGHT + text_h + 14
        wide, tall = (OPEN_WIDTH, open_height) if state["expanded"] else (closed_w, WINDOW_HEIGHT)
        x, y = pill_origin(screen, wide, height=tall)
        window.setFrame_display_(ui.NSMakeRect(x, y, wide, tall), True)
        copy.setFrameOrigin_((wide - 12 - copy_w, 10))
        scroll.setHidden_(not state["expanded"])
        window.invalidateShadow()

    def expand(sender=None):
        if state["expanded"]:
            return
        state["expanded"] = True
        layout()
        if not preview:
            window.makeKeyWindow()
        window.makeFirstResponder_(body)

    def draw_title(view, width, height, down):
        title.drawAtPoint_((LEFT, (HEIGHT - title_h) / 2.0 + 1.0))

    words = ui.button(content, TITLE_TEXT, ui.make_look(draw=draw_title, radius=RADIUS),
                      (0, 0, LEFT + title_w + 7, HEIGHT), expand,
                      label=TITLE_TEXT + ". Edit the text")
    words.setToolTip_("Click to edit")
    copy = ui.button(content, "Copy", copy_look, (closed_w - 12 - copy_w, 10, copy_w, 34),
                     lambda _: close(used_copy=True))
    layout()
    if preview:
        return {"window": window, "content": content, "body": body, "expand": expand,
                "copy": copy, "scroll": scroll}

    def clicked_elsewhere(event):
        # Global only: clicks on the pill itself never reach this.
        spot = AppKit.NSEvent.mouseLocation()
        if not frame_contains(flat(window.frame()), spot.x, spot.y):
            close()

    def key_pressed(event):
        # Local only: Escape typed in another app never reaches this.
        if event.keyCode() == KEY_ESCAPE:
            close()
            return None
        return event

    monitors = (
        AppKit.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
            LEFT_MOUSE_DOWN_MASK, clicked_elsewhere),
        AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
            AppKit.NSEventMaskKeyDown, key_pressed),
    )
    window.orderFrontRegardless()
    deadline = time.time() + LIFETIME_SECONDS
    while monitors:
        if select.select([sys.stdin], [], [], 0)[0] and sys.stdin.readline() == "":
            # The runtime is gone or is showing a newer pill.
            close()
        if time.time() > deadline and not state["expanded"]:
            close()
        # runMode alone never takes events off the queue, so clicks and keys
        # were lost (issue #33). Take one event a pass and hand it over.
        event = app.nextEventMatchingMask_untilDate_inMode_dequeue_(
            AppKit.NSEventMaskAny, AppKit.NSDate.dateWithTimeIntervalSinceNow_(0.05),
            AppKit.NSDefaultRunLoopMode, True)
        if event is not None:
            app.sendEvent_(event)


def main():
    transcript = parse_payload(sys.stdin.readline())
    if not transcript.strip():
        sys.stdout.write(json.dumps({"type": "empty_dismissed"}) + "\n")
        sys.stdout.flush()
        return
    run_popup(transcript)


if __name__ == "__main__":
    main()
