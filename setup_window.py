"""First-run setup: key, microphone, permission, a first dictation, done.

One fixed window. The left side says what to do, the right side shows it.
The Rust runtime owns every fact here: whether the key is missing, whether
macOS trusts the process that types, and whether a dictation really
landed. Nothing on screen turns "done" without one of those, and every
unfinished step can be left with Finish later.
"""

import subprocess
import threading

import app_window as shared
import bolo_brand
from dashboard_window import key_phrase

WIDTH = 820
HEIGHT = 540
LEFT_W = 372
PAD = 34
SAMPLE = "Meeting moved to three. See you there."


def heading(screen, facts, done=False):
    key = key_phrase(facts["hotkey"])
    return {
        shared.SCREEN_CONNECT_SPEECH: "Add your Telnyx key",
        shared.SCREEN_MICROPHONE: "Let Bolo hear you",
        shared.SCREEN_ACCESSIBILITY: "Let Bolo type for you",
        shared.SCREEN_PRACTICE: "Hold {0} and talk".format(key),
        shared.SCREEN_READY: "Bolo is ready",
    }[screen]


def body(screen, facts, done=False):
    key = key_phrase(facts["hotkey"])
    if screen == shared.SCREEN_CONNECT_SPEECH:
        return "Telnyx turns your speech into text. Bolo keeps the key on this Mac."
    if screen == shared.SCREEN_MICROPHONE:
        if facts["microphones"] == 0:
            return ("Bolo can\u2019t find a microphone. Connect one, or check Microphone in "
                    "System Settings.")
        return ("Click Allow when macOS asks for the microphone. Bolo records only while you "
                "hold {0}.".format(key))
    if screen == shared.SCREEN_ACCESSIBILITY:
        if facts["trust"] == "ok":
            return "Bolo is turned on in Accessibility."
        return ("Open Accessibility in System Settings and turn on Bolo. This window moves on by "
                "itself when it\u2019s done.")
    if screen == shared.SCREEN_PRACTICE:
        if done:
            return "Bolo typed that."
        return "Say \u201c{0}\u201d Then let go.".format(SAMPLE)
    return "Hold {0} in any app and talk. Find Bolo in the menu bar.".format(key)


def primary(screen, facts, done=False, restart=False):
    """(title, action) of the main button, or None while Bolo is waiting."""
    if screen == shared.SCREEN_CONNECT_SPEECH:
        return "Save key", "save_key"
    if screen == shared.SCREEN_ACCESSIBILITY:
        if facts["trust"] != "ok":
            return "Open System Settings", "open_settings"
        if restart:
            return shared.RESTART_TITLE, "restart"
        return "Continue", "advance"
    if screen == shared.SCREEN_PRACTICE:
        return ("Continue", "advance") if done else None
    if screen == shared.SCREEN_READY:
        return "Done", "finish"
    return "Continue", "advance"


class Setup:
    def __init__(self, payload, preview=False, dark=None):
        import AppKit

        import bolo_ui

        self.ui = bolo_ui
        self.preview = bool(preview)
        self.forced_dark = dark
        self.facts = shared.runtime_facts(payload)
        self.queue = shared.onboarding_screen_queue(payload)
        start = payload.get("screen")
        self.screen = start if start in self.queue else self.queue[0]
        self.done = False
        self.restart_needed = False
        self.live = False
        self.checking = False
        self.key_draft = ""
        self.message = None
        self.practice_text = ""
        self.parts = {}
        # Trust is polled only while the permission step is showing.
        self.accessibility = {"active": False, "next_check": 0.0}

        self.app = AppKit.NSApplication.sharedApplication()
        self.app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
        self.dark = self._is_dark(self.app) if dark is None else bool(dark)
        self.window, self.content = bolo_ui.window(
            payload.get("title") or "Set up Bolo", WIDTH, HEIGHT, self.colors,
            resizable=False, dark=dark)
        if not self.preview:
            bolo_ui.edit_menu(self.app)
        self.content.on_appearance = self.appearance_changed
        self.render()

    @property
    def colors(self):
        return bolo_brand.theme(self.dark)

    @staticmethod
    def _is_dark(thing):
        try:
            return bool(bolo_brand.is_dark(thing.effectiveAppearance()))
        except Exception:
            return False

    def appearance_changed(self):
        dark = self._is_dark(self.window) if self.forced_dark is None else self.forced_dark
        if dark != self.dark:
            self.dark = dark
            self.window.setBackgroundColor_(self.ui.color(self.colors["page"]))
            self.content.face = self.colors["page"]
            self.render()

    # ---- drawing ----

    def render(self):
        ui, colors = self.ui, self.colors
        if "practice" in self.parts:
            self.practice_text = str(self.parts["practice"].string())
        ui.clear(self.content)
        self.parts = {}
        shared.STATE["screen"] = self.screen
        waiting = self.screen == shared.SCREEN_ACCESSIBILITY and self.facts["trust"] != "ok"
        if waiting and not self.accessibility["active"]:
            self.accessibility["next_check"] = 0.0
        self.accessibility["active"] = waiting

        step = "Step {0} of {1}".format(self.queue.index(self.screen) + 1, len(self.queue))
        ui.label(self.content, ui.styled(step, ui.system_font(13.5), colors["soft"]),
                 PAD, 72, 300, wrap=False)
        title = ui.styled(
            heading(self.screen, self.facts, self.done), bolo_brand.display_font(50, 650, 90),
            colors["ink"], tracking=-0.022, line_height=48)
        title = ui.label(self.content, title, PAD, 107,
                         ui.balanced_width(title, LEFT_W - 2 * PAD))
        text = ui.label(self.content, ui.styled(
            body(self.screen, self.facts, self.done), ui.system_font(15.5), colors["soft"],
            line_height=23.2), PAD, 107 + title.bolo_height + 11, LEFT_W - 2 * PAD)
        if self.message:
            y = text.frame().origin.y + text.bolo_height + 14
            self.parts["message"] = ui.label(self.content, ui.styled(
                self.message[0], ui.system_font(13.5),
                colors["soft" if self.message[1] else "bad"], line_height=19),
                PAD, y, LEFT_W - 2 * PAD)
        self._buttons()
        side = ui.box(self.content, (LEFT_W, 0, WIDTH - LEFT_W, HEIGHT), colors["side"])
        getattr(self, "_show_" + self.screen)(side)

    def _buttons(self):
        ui, colors = self.ui, self.colors
        x = PAD
        choice = primary(self.screen, self.facts, self.done, self.restart_needed)
        if choice is not None:
            title, action = choice
            if self.checking:
                title = "Checking"
            view = ui.key_button(self.content, title, colors, PAD, HEIGHT - 72,
                                 lambda _: getattr(self, action)(), height=40)
            view.setKeyEquivalent_("\r")
            view.setEnabled_(not self.checking)
            self.parts["primary"] = view
            x += view.frame().size.width + 22
        if self.screen != shared.SCREEN_READY:
            later = ui.link(self.content, "Finish later", colors, x, HEIGHT - 69,
                            lambda _: self.finish_later(), underline=False)
            later.setKeyEquivalent_("\x1b")
            self.parts["later"] = later

    def _show_connect_speech(self, side):
        ui, colors = self.ui, self.colors
        ui.label(side, ui.styled("Telnyx API key", ui.system_font(14, ui.SEMIBOLD),
                                 colors["ink"]), 38, 206, 300, wrap=False)
        view = ui.field(side, colors, (38, 234, 372, 44), "Paste your key", "Telnyx API key",
                        secure=True, on_enter=lambda _: self.save_key(), size=15)
        view.setStringValue_(self.key_draft)
        view.setEnabled_(not self.checking)
        self.parts["key"] = view
        self.parts["get_key"] = ui.link(side, "Get an API key", colors, 38, 288,
                                        lambda _: self.open_url(
                                            shared.WIZARD_PROVIDER_LINKS["telnyx"]))

    def _show_microphone(self, side):
        """The question macOS is about to ask, with Allow already the obvious answer."""
        ui, colors = self.ui, self.colors
        card = ui.box(side, (84, 158, 280, 218), colors["field"], radius=16,
                      lip=colors["quiet_lip"], depth=3)
        card.setAccessibilityElement_(True)
        card.setAccessibilityRole_(ui.AppKit.NSAccessibilityImageRole)
        card.setAccessibilityLabel_("macOS asking to let Bolo use the microphone")
        mark = ui.BoloMark.alloc().initWithFrame_(ui.NSMakeRect(118, 22, 44, 44))
        mark.colors = colors
        card.addSubview_(mark)
        ui.label(card, ui.styled("\u201cBolo\u201d would like to access the microphone.",
                                 ui.system_font(14.5, ui.SEMIBOLD), colors["ink"],
                                 line_height=20, align=1), 24, 82, 232)
        for y, title, face, ink in ((132, "Allow", colors["key"], colors["key_ink"]),
                                    (170, "Don\u2019t Allow", colors["chip"], colors["soft"])):
            row = ui.box(card, (24, y, 232, 30), face, radius=8)
            ui.label(row, ui.styled(title, ui.system_font(13.5, ui.MEDIUM), ink, align=1),
                     0, 6, 232)

    def _show_accessibility(self, side):
        ui, colors = self.ui, self.colors
        ui.label(side, ui.styled("Accessibility", ui.system_font(14, ui.SEMIBOLD),
                                 colors["ink"]), 42, 153, 300, wrap=False)
        card = ui.box(side, (38, 183, 372, 173), colors["field"], radius=14,
                      lip=colors["quiet_lip"], depth=3)
        card.setAccessibilityElement_(True)
        card.setAccessibilityRole_(ui.AppKit.NSAccessibilityImageRole)
        card.setAccessibilityLabel_("Bolo switched on in the Accessibility list")
        for index, name in enumerate(("Another app", "Bolo", "Another app")):
            top, on = index * 57, name == "Bolo"
            if index:
                ui.box(card, (0, top - 1, 372, 1), colors["rule"])
            if on:
                icon = ui.BoloMark.alloc().initWithFrame_(ui.NSMakeRect(16, top + 13, 30, 30))
                icon.colors = colors
                card.addSubview_(icon)
            else:
                ui.box(card, (16, top + 13, 30, 30), colors["rule"], radius=8)
            ui.label(card, ui.styled(name, ui.system_font(14.5, ui.SEMIBOLD if on else 0.0),
                                     colors["ink" if on else "soft"]), 58, top + 19, 200,
                     wrap=False)
            switch = ui.box(card, (316, top + 16, 40, 24), colors["button" if on else "edge"],
                            radius=12)
            knob = colors["button_ink"] if on else colors["field"]
            ui.box(switch, (19 if on else 3, 3, 18, 18), knob, radius=9)
        ui.label(side, ui.styled("Bolo not in the list? Click + and pick it from Applications.",
                                 ui.system_font(13.5), colors["soft"], line_height=19),
                 42, 369, 366)

    def _show_practice(self, side):
        ui, colors = self.ui, self.colors
        ui.label(side, ui.styled("Your words appear here", ui.system_font(14, ui.SEMIBOLD),
                                 colors["ink"]), 38, 106, 300, wrap=False)
        card = ui.box(side, (38, 134, 372, 131), colors["field"], radius=14,
                      lip=colors["quiet_lip"], depth=3)
        _, view = ui.text_area(card, (18, 14, 336, 102))
        font = bolo_brand.display_font(25, 520, 94)
        paragraph = ui.NSMutableParagraphStyle.alloc().init()
        paragraph.setMinimumLineHeight_(30)
        paragraph.setMaximumLineHeight_(30)
        view.setDefaultParagraphStyle_(paragraph)
        view.setRichText_(False)
        view.setTypingAttributes_({
            ui.AppKit.NSFontAttributeName: font,
            ui.AppKit.NSForegroundColorAttributeName: ui.color(colors["ink"]),
            ui.AppKit.NSParagraphStyleAttributeName: paragraph})
        view.setString_(self.practice_text)
        view.setFont_(font)
        view.setTextColor_(ui.color(colors["ink"]))
        view.setInsertionPointColor_(ui.color(colors["ink"]))
        view.setAccessibilityLabel_("Your words appear here")
        self.parts["practice"] = view
        cap = ui.keycap(side, colors, self.facts["hotkey"], (124, 300, 200, 132), name=heading(
            self.screen, self.facts))
        cap.setLive_(self.live)
        self.parts["keycap"] = cap
        # Dictation types wherever the cursor is, so it has to be in here.
        self.window.makeFirstResponder_(view)

    def _show_ready(self, side):
        """Where Bolo went: its mark in the menu bar."""
        ui, colors = self.ui, self.colors
        card = ui.box(side, (38, 214, 372, 75), colors["field"], radius=14,
                      lip=colors["quiet_lip"], depth=3)
        card.setAccessibilityElement_(True)
        card.setAccessibilityRole_(ui.AppKit.NSAccessibilityImageRole)
        card.setAccessibilityLabel_("The Bolo mark in the menu bar")
        mark = ui.BoloMark.alloc().initWithFrame_(ui.NSMakeRect(176, 24, 24, 24))
        mark.colors, mark.letter_only = colors, True
        card.addSubview_(mark)
        for x, name in ((222, "wifi"), (260, "battery.75percent")):
            image = ui.AppKit.NSImageView.alloc().initWithFrame_(ui.NSMakeRect(x, 24, 28, 24))
            image.setImage_(ui.symbol(name, 15, colors["soft"]))
            card.addSubview_(image)
        ui.label(card, ui.styled("9:41", ui.system_font(14.5, ui.MEDIUM), colors["soft"]),
                 306, 26, 60, wrap=False)

    # ---- what the buttons do ----

    def advance(self):
        index = self.queue.index(self.screen)
        if index + 1 < len(self.queue):
            self.message = None
            self.screen = self.queue[index + 1]
            self.render()
        return self.screen

    def save_key(self):
        if self.checking:
            return
        self.key_draft = str(self.parts["key"].stringValue()).strip()
        if not self.key_draft:
            self.message = ("Paste your Telnyx API key first.", False)
            self.render()
            return
        self.checking, self.message = True, None
        self.render()
        key = self.key_draft

        def work():
            verdict = shared.validate_and_save_key(key)
            self.on_main(lambda: self.key_checked(*verdict))

        threading.Thread(target=work, daemon=True).start()

    def on_main(self, call):
        from Foundation import NSOperationQueue

        NSOperationQueue.mainQueue().addOperationWithBlock_(call)

    def key_checked(self, verdict, detail):
        self.checking = False
        if verdict == "valid":
            self.key_draft = ""
            self.facts["key_missing"] = False
            self.advance()
        else:
            self.message = (detail, False)
            self.render()

    def open_settings(self):
        if not self.preview:
            subprocess.Popen(shared.open_settings_command())

    def open_url(self, url):
        if not self.preview:
            subprocess.Popen(["open", url])

    def restart(self):
        command = shared.targeted_restart_command(shared.is_bundle_mode())
        if command is not None and not self.preview:
            subprocess.Popen(command)

    def finish(self):
        shared.STATE["user_done"] = True
        shared.STATE["finish_button"] = True

    def finish_later(self):
        shared.STATE["user_done"] = True
        shared.STATE["finish_button"] = False

    # ---- what the runtime reports ----

    def practice_done(self):
        """A real dictation landed; the runtime confirmed it could type."""
        shared.STATE["practice_done"] = True
        self.done = True
        if self.screen == shared.SCREEN_PRACTICE:
            self.render()

    def apply_trust(self, trusted, restart_needed):
        if not trusted:
            self.facts["trust"] = "warn"
            return
        self.facts["trust"] = "ok"
        self.restart_needed = bool(restart_needed)
        if self.screen != shared.SCREEN_ACCESSIBILITY:
            return
        if self.restart_needed:
            self.message = ("Bolo is allowed. Restart it to finish." if shared.is_bundle_mode()
                            else "Bolo is allowed. Run ./restart.sh to finish.", True)
            self.render()
        else:
            self.advance()

    def set_phase(self, phase):
        self.live = phase in ("connecting", "dictating", "listening")
        if "keycap" in self.parts:
            self.parts["keycap"].setLive_(self.live)


def build_setup_ui(payload, preview=False, dark=None):
    view = Setup(payload, preview=preview, dark=dark)
    delegate = shared.window_delegate()
    view.window.setDelegate_(delegate)
    activate = shared.wizard_should_activate(payload)
    if not preview:
        shared.show_wizard_window(view.app, view.window, activate)
    return {"app": view.app, "window": view.window, "content": view.content, "setup": view,
            "delegate": delegate, "accessibility": view.accessibility, "activate": activate,
            "preview": bool(preview)}
