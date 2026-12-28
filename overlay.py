#!/usr/bin/env python3
"""The dictation pill: one line near the bottom of the screen.

Orange means the microphone is on, and nothing else is orange. The bars
follow the real input level, so a pill that says Listening over flat bars
means Bolo hears silence. Once the key is up the pill turns dark, first
writing it down and then typed. The panel never takes focus and ignores
the mouse, so typing and the held key are untouched while it shows.

The runtime starts this process once and keeps it, because loading Python and
AppKit takes far longer than showing the pill. Each dictation gets a new
window, so the pill opens on the display and Space in use at that moment.

Protocol: one JSON object per stdin line. {"phase", "text"} shows a state,
{"level": 0 to 1} moves the bars and {"hide": true} puts the pill away. A
message with "answer": true gets one line on stdout once it is done, so the
runtime can replace a pill that is stuck. The pill also hides after
STALL_TIMEOUT seconds without a message, and the process ends when stdin
closes, so a dead runtime leaves nothing behind.
"""

import json
import math
import os
import queue
import sys
import threading
import time

import bolo_brand

HEIGHT = 54
LIP = 4
WINDOW_HEIGHT = HEIGHT + LIP
RADIUS = 17
LEFT, RIGHT, GAP = 18, 22, 14
MAX_WIDTH = 620
BOTTOM_MARGIN = 206
STALL_TIMEOUT = 45.0
# How long the main thread gets to finish once the runtime is gone.
EXIT_TIMEOUT = 2.0
FRAME_SECONDS = 0.033

BARS = (10, 18, 30, 22, 34, 26, 14, 28, 20, 12)
BAR_W, BAR_GAP = 4, 3
QUIET = 0.22

LISTENING, WORKING, DONE, FAILED, PLAIN = "listening", "working", "done", "failed", "plain"

# Every phase the runtime sends, with what the pill says and how it looks.
PHASES = {
    "dictating": ("Listening", LISTENING),
    "listening": ("Listening", LISTENING),
    "connecting": ("Listening", LISTENING),
    "thinking": ("Writing it down", WORKING),
    "transcribing": ("Writing it down", WORKING),
    "processing": ("Writing it down", WORKING),
    "inserting": ("Writing it down", WORKING),
    "inserted": ("Typed", DONE),
    "copied": ("Typed", DONE),
    "success": ("Typed", DONE),
    "clipboard": ("Copied", DONE),
    "final": ("Done", DONE),
    "error": ("Not transcribed", FAILED),
    "cancelled": ("Cancelled", PLAIN),
    "cancelled_saved": ("Cancelled, saved in Dictations", PLAIN),
}
ICON_W = {
    LISTENING: len(BARS) * BAR_W + (len(BARS) - 1) * BAR_GAP,
    WORKING: 31, DONE: 20, FAILED: 20, PLAIN: 0,
}


def phase_label(phase):
    return PHASES.get(phase, PHASES["dictating"])[0]


def phase_look(phase):
    return PHASES.get(phase, PHASES["dictating"])[1]


def tail_words(text, fits):
    """The newest words that fit on one line, oldest dropped first."""
    words = str(text or "").split()[-24:]
    while len(words) > 1 and not fits(words):
        words = words[1:]
    return words


def bar_heights(level):
    """Bar heights for one input level: flat in silence, full when loud."""
    level = max(0.0, min(1.0, level))
    return [max(2.0, bar * (QUIET + (1.0 - QUIET) * level)) for bar in BARS]


def ease_level(shown, target):
    """Rise with the voice at once and settle back slowly."""
    return shown + (target - shown) * (0.55 if target > shown else 0.18)


def dot_strengths(seconds):
    """Opacity of the three working dots; one full pass a second."""
    return [0.35 + 0.65 * max(0.0, math.cos(2 * math.pi * (seconds - i / 5.0))) for i in range(3)]


# --- Pure placement geometry (no AppKit import needed to test) ---
#
# Frames are plain (x, y, width, height) tuples in the same global
# bottom-left coordinate space NSScreen.frame()/visibleFrame() and
# NSEvent.mouseLocation() use, so multi-monitor layouts (secondary
# display to the left with negative x origin, vertically stacked
# monitors, a Dock eating the bottom of a visibleFrame) are unit
# testable without a live display.


def frame_contains(frame, px, py):
    """True when the point lies inside the open frame rectangle."""
    x, y, width, height = frame
    return x <= px < x + width and y <= py < y + height


def choose_screen(mouse_x, mouse_y, screens):
    """Pick the screen whose frame contains the mouse pointer.

    Adapted in spirit from OpenSuperWhisper's
    Utils/FocusUtils.swift chooseIndicatorPoint(mouseposition:): the
    current mouse position is the fastest cue for the display the user
    is actively working on, with no AX caret queries and no extra
    permissions. Callers pass the screens main-screen-first, so when no
    frame contains the point the first (main) screen wins as the
    fallback; None means no screens at all.
    """
    ordered = list(screens)
    for frame in ordered:
        if frame_contains(frame, mouse_x, mouse_y):
            return frame
    return ordered[0] if ordered else None


def pill_origin(screen, width, height=WINDOW_HEIGHT, margin=BOTTOM_MARGIN):
    """Center-bottom origin of a pill of `width` inside one screen.

    The x is recentered on every width change so the pill grows and
    shrinks symmetrically. Clamp its origin to the screen edges, including
    displays with a negative origin. The y keeps the pill above the Dock because the
    caller passes a visibleFrame, and it never pushes past the top of a
    short screen.
    """
    if screen is None:
        return 0.0, margin
    x, y, sw, sh = screen
    left = x + (sw - width) / 2.0
    left = max(x, min(left, x + sw - width))
    bottom = y + margin
    if bottom + height > y + sh:
        bottom = y + sh - height
    bottom = max(y, bottom)
    return left, bottom


def _views():
    """The drawing view, registered once per process."""
    cached = globals().get("_PILL_VIEW")
    if cached is not None:
        return cached
    from AppKit import NSView

    class BoloPillView(NSView):
        look = LISTENING
        string = None
        level = 0.0
        started = 0.0
        still = False

        def isFlipped(self):
            return True

        def drawRect_(self, rect):
            import bolo_ui as ui

            live = self.look == LISTENING
            ink = bolo_brand.LIVE_INK if live else (1.0, 1.0, 1.0)
            width = self.bounds().size.width
            ui.color(bolo_brand.LIVE_LIP if live else (0, 0, 0)).setFill()
            ui.rounded(0, LIP, width, HEIGHT, RADIUS).fill()
            ui.color(bolo_brand.LIVE if live else bolo_brand.LIGHT["key"]).setFill()
            ui.rounded(0, 0, width, HEIGHT, RADIUS).fill()
            middle = HEIGHT / 2.0
            if live:
                ui.color(ink).setFill()
                for index, height in enumerate(bar_heights(self.level)):
                    ui.rounded(LEFT + index * (BAR_W + BAR_GAP), middle - height / 2.0,
                               BAR_W, height, BAR_W / 2.0).fill()
            elif self.look == WORKING:
                seconds = 0.0 if self.still else time.time() - self.started
                strengths = (1.0, 0.6, 0.3) if self.still else dot_strengths(seconds)
                for index, strength in enumerate(strengths):
                    ui.color(ink, strength).setFill()
                    ui.rounded(LEFT + index * 12, middle - 3.5, 7, 7, 3.5).fill()
            elif self.look in (DONE, FAILED):
                failed = self.look == FAILED
                image = ui.symbol("xmark" if failed else "checkmark", 14.0,
                                  bolo_brand.DARK["bad"] if failed else ink, ui.SEMIBOLD)
                if image is not None:
                    ui.draw_image(image, LEFT + (20 - image.size().width) / 2.0,
                                  middle - image.size().height / 2.0)
            if self.string is not None:
                x = LEFT + ICON_W[self.look] + (GAP if ICON_W[self.look] else 0)
                height = ui.text_size(self.string)[1]
                self.string.drawAtPoint_((x, middle - height / 2.0 + 1.0))

    globals()["_PILL_VIEW"] = BoloPillView
    return BoloPillView


def pill_string(phase, text=""):
    """What the pill says, all in one size and weight."""
    import bolo_ui as ui

    look = phase_look(phase)
    ink = bolo_brand.LIVE_INK if look == LISTENING else (1.0, 1.0, 1.0)

    def line(value):
        return ui.styled(value, bolo_brand.display_font(20, 560, 100), ink)

    room = MAX_WIDTH - LEFT - RIGHT - ICON_W[look] - (GAP if ICON_W[look] else 0)
    note = " ".join(str(text or "").split())
    if note and look == LISTENING:
        words = tail_words(note, lambda some: ui.text_size(line(" ".join(some)))[0] <= room)
        return line(" ".join(words))
    if note and ui.text_size(line(note))[0] <= room:
        return line(note)
    return line(phase_label(phase))


def pill_width(phase, string):
    import bolo_ui as ui

    icon = ICON_W[phase_look(phase)]
    width = LEFT + icon + (GAP if icon else 0) + ui.text_size(string)[0] + RIGHT
    return float(min(MAX_WIDTH, math.ceil(width)))


def flat(rect):
    return (float(rect.origin.x), float(rect.origin.y),
            float(rect.size.width), float(rect.size.height))


def active_screen(follow_mouse=True):
    """Visible frame of the display being used; the main one without a mouse."""
    from AppKit import NSEvent, NSScreen

    screens = list(NSScreen.screens() or [])
    if not screens:
        return 0.0, 0.0, 1440.0, 900.0
    if not follow_mouse:
        return flat(screens[0].visibleFrame())
    mouse = NSEvent.mouseLocation()
    frames = [flat(screen.frame()) for screen in screens]
    return flat(screens[frames.index(choose_screen(mouse.x, mouse.y, frames))].visibleFrame())


def floating_panel(panel_class, frame):
    """A clear, borderless panel above other windows that takes no focus."""
    import AppKit

    window = panel_class.alloc().initWithContentRect_styleMask_backing_defer_(
        AppKit.NSMakeRect(*frame),
        AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel,
        AppKit.NSBackingStoreBuffered, False)
    window.setLevel_(AppKit.NSFloatingWindowLevel + 1)
    window.setOpaque_(False)
    window.setBackgroundColor_(AppKit.NSColor.clearColor())
    window.setHasShadow_(True)
    window.setHidesOnDeactivate_(False)
    window.setCollectionBehavior_(
        AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
        | AppKit.NSWindowCollectionBehaviorTransient
        | AppKit.NSWindowCollectionBehaviorIgnoresCycle)
    return window


def start_app():
    import AppKit

    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    app.finishLaunching()
    return app


def open_pill(follow_mouse=True):
    """A new pill window, not yet on screen."""
    import AppKit

    # The display is chosen once, so the pill never jumps mid-sentence.
    screen = active_screen(follow_mouse=follow_mouse)
    window = floating_panel(AppKit.NSPanel, (0, 0, 200, WINDOW_HEIGHT))
    window.setReleasedWhenClosed_(False)
    window.setIgnoresMouseEvents_(True)
    pill = _views().alloc().initWithFrame_(AppKit.NSMakeRect(0, 0, 200, WINDOW_HEIGHT))
    pill.still = bool(
        AppKit.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion())
    pill.started = time.time()
    window.setContentView_(pill)

    def render(phase, text=""):
        look = phase_look(phase)
        if look != pill.look:
            pill.started = time.time()
        pill.look = look
        pill.string = pill_string(phase, text)
        pill.setAccessibilityLabel_(str(pill.string.string()))
        width = pill_width(phase, pill.string)
        x, y = pill_origin(screen, width)
        window.setFrame_display_(AppKit.NSMakeRect(x, y, width, WINDOW_HEIGHT), True)
        window.invalidateShadow()
        pill.setNeedsDisplay_(True)

    return {"window": window, "content": pill, "render": render}


def run_overlay(preview):
    """Build the pill for `{"phase", "text", "level"}` without showing it."""
    start_app()
    ui = open_pill(follow_mouse=False)
    ui["content"].level = float(preview.get("level") or 0.0)
    ui["render"](preview.get("phase") or "dictating", preview.get("text") or "")
    return ui


def warm_up():
    """Draw every look once, so fonts and symbols are loaded before they are needed."""
    ui = open_pill()
    pill = ui["content"]
    for phase in ("dictating", "thinking", "copied", "error", "cancelled"):
        ui["render"](phase)
        bounds = pill.bounds()
        pill.cacheDisplayInRect_toBitmapImageRep_(
            bounds, pill.bitmapImageRepForCachingDisplayInRect_(bounds))
    ui["window"].close()


def read_messages(fd, inbox, wake):
    """Pass stdin lines to the main thread, then None when the runtime is gone."""
    buffer = b""
    while True:
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        lines = (buffer + chunk).split(b"\n")
        buffer = lines.pop()
        for line in lines:
            inbox.put(parse_message(line))
        wake()
    inbox.put(None)
    wake()
    # Reached only when the main thread is stuck.
    time.sleep(EXIT_TIMEOUT)
    os._exit(0)


def waiting(inbox):
    """Everything that has arrived, oldest first."""
    messages = []
    while True:
        try:
            messages.append(inbox.get_nowait())
        except queue.Empty:
            return messages


class PillHost:
    """Shows one pill at a time and keeps the process ready for the next."""

    def __init__(self, answer, open_window=open_pill):
        self.answer = answer
        self.open_window = open_window
        self.ui = None
        self.phase = None
        self.target = 0.0
        self.heard_at = 0.0

    def handle(self, messages, now):
        """Apply messages in order; only the newest state is drawn."""
        state, answers = None, 0
        for message in messages:
            self.heard_at = now
            answers += message.get("answer", False)
            if "level" in message:
                self.target = message["level"]
            if "phase" in message:
                state = message
            if message.get("hide"):
                state = None
                self.hide()
        if state is not None:
            self.show(state["phase"], state.get("text", ""))
        for _ in range(answers):
            self.answer()

    def show(self, phase, text):
        opening = self.ui is None
        if opening:
            self.ui = self.open_window()
        self.phase = phase
        self.ui["render"](phase, text)
        if opening:
            self.ui["window"].orderFrontRegardless()

    def hide(self):
        if self.ui is not None:
            self.ui["window"].close()
        self.ui, self.phase, self.target = None, None, 0.0

    def tick(self, now):
        """One animation frame."""
        if self.ui is None:
            return
        if now - self.heard_at > STALL_TIMEOUT:
            self.hide()
            return
        pill, look = self.ui["content"], phase_look(self.phase)
        if look == LISTENING:
            level = ease_level(pill.level, self.target)
            if abs(level - pill.level) > 0.004:
                pill.level = level
                pill.setNeedsDisplay_(True)
        elif look == WORKING and not pill.still:
            pill.setNeedsDisplay_(True)


def answer():
    try:
        os.write(1, b"ok\n")
    except OSError:
        pass


def serve():
    """Follow stdin until the runtime closes it."""
    import AppKit
    import Foundation
    import objc

    app = start_app()
    # Without this macOS slows a process that shows nothing, and the pill
    # would be late after a quiet hour. It does not keep the Mac awake.
    activity = Foundation.NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
        Foundation.NSActivityUserInitiatedAllowingIdleSystemSleep
        | Foundation.NSActivityLatencyCritical,
        "Show the dictation pill at once")
    inbox = queue.SimpleQueue()

    def wake():
        with objc.autorelease_pool():
            app.postEvent_atStart_(
                AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(  # noqa: E501
                    AppKit.NSEventTypeApplicationDefined, (0, 0), 0, 0, 0, None, 0, 0, 0),
                False)

    host = PillHost(answer)
    with objc.autorelease_pool():
        warm_up()
    threading.Thread(target=read_messages, args=(sys.stdin.fileno(), inbox, wake),
                     daemon=True).start()
    frame_at = 0.0
    while activity is not None:
        with objc.autorelease_pool():
            if host.ui is None:
                until = AppKit.NSDate.distantFuture()
            else:
                until = AppKit.NSDate.dateWithTimeIntervalSinceNow_(
                    max(0.0, frame_at - time.monotonic()))
            event = app.nextEventMatchingMask_untilDate_inMode_dequeue_(
                AppKit.NSEventMaskAny, until, AppKit.NSDefaultRunLoopMode, True)
            if event is not None:
                app.sendEvent_(event)
            messages = waiting(inbox)
            now = time.monotonic()
            if None in messages:
                break
            host.handle(messages, now)
            if now >= frame_at:
                frame_at = now + FRAME_SECONDS
                host.tick(now)
    host.hide()
    os._exit(0)


def parse_message(line):
    """One stdin line with only usable fields; damage becomes an empty message."""
    try:
        value = json.loads(line)
    except ValueError:
        return {}
    if not isinstance(value, dict):
        return {}
    out = {}
    level = value.get("level")
    if isinstance(level, (int, float)) and not isinstance(level, bool) and level == level:
        out["level"] = max(0.0, min(1.0, float(level)))
    if isinstance(value.get("phase"), str):
        out["phase"] = value["phase"]
        out["text"] = value.get("text") if isinstance(value.get("text"), str) else ""
    for flag in ("hide", "answer"):
        if value.get(flag) is True:
            out[flag] = True
    return out


if __name__ == "__main__":
    serve()
