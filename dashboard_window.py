#!/usr/bin/env python3
"""The Bolo window: Dictations, Words, Styles and Settings.

The Rust runtime starts this helper with a "dashboard" payload and keeps
talking over stdin: `dashboard_update` lines refresh the facts,
`dashboard_phase` lines say whether the microphone is on, and
`dashboard_action_reply` lines answer requests. The window prints one
`dashboard_action` JSON line per request on stdout.

Everything shown comes from that payload. No file path, key or log line
reaches the screen, and no number is estimated. Learned words and style
instructions are written straight to their files through the locked
helpers in app_window. The drawing and its reasons are in DESIGN.md.
"""

import json
import re
import statistics
import sys
import time

import bolo_brand

WIDTH = 1040
HEIGHT = 680
MIN_SIZE = (960, 600)
SIDEBAR_W = 204
LIST_W = 290

PAGES = ("dictations", "words", "styles", "settings", "speed")
NAV = (("dictations", "Dictations", "text.alignleft"), ("words", "Words", "textformat"),
       ("styles", "Styles", "pencil"), ("settings", "Settings", "slider.horizontal.3"))
CLEANUP_TITLES = {"auto": "Auto", "on": "On", "off": "Off", "grammar": "Grammar (local)"}
CLEANUP_MODES = tuple(CLEANUP_TITLES)
LANGUAGE_TITLES = {"en-US": "English, US", "en-IN": "English, India",
                   "en-GB": "English, UK", "auto": "Auto detect"}
STYLE_KEYS = ("default", "email", "chat", "notes")
MODEL_TITLES = {"english": "English", "multilingual": "Multilingual"}
WORD_KINDS = ("term", "alias", "replacement")
# The key codes macOS reports for the keys hotkey.py can listen to.
HOTKEY_CODES = {
    58: "left_option", 61: "right_option", 62: "right_control", 60: "right_shift",
    63: "fn", 57: "caps_lock", 122: "f1", 120: "f2", 99: "f3", 118: "f4", 96: "f5",
    97: "f6", 98: "f7", 100: "f8", 101: "f9", 109: "f10", 103: "f11", 111: "f12",
    105: "f13", 107: "f14", 113: "f15", 106: "f16", 64: "f17", 79: "f18", 80: "f19",
}
KNOWN_HOTKEYS = tuple(HOTKEY_CODES.values())
LIVE_PHASES = ("connecting", "dictating", "listening")
FILLERS = {"um", "uh", "uhm", "umm", "hmm", "er", "erm", "ah"}
SAVED_LINE = "Saved. Applies from your next dictation."
WORD_LIMIT = 200

PLAIN_ACTIONS = ("refresh", "restart", "open_setup", "fix_accessibility", "check_updates",
                 "health_check", "open_log", "clear_history")
FAILED_AUDIO_ACTIONS = ("retry_failed_audio", "delete_failed_audio")
# Kept recordings are named by the runtime with a millisecond stamp and an
# optional duplicate counter; nothing else is ever sent back.
FAILED_AUDIO_ID = re.compile(r"^[0-9]{1,20}(-[0-9]{1,4})?$")
BUNDLE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,154}$")


def _text(value, name, default=""):
    raw = value.get(name)
    return raw if isinstance(raw, str) else default


def _dicts(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _whole(value, default=0):
    return value if type(value) is int and value >= 0 else default


def validate_dashboard(value):
    """Normalize one payload; None when it is not an object.

    Every field falls back to a safe default, so one bad field never
    breaks the window.
    """
    if not isinstance(value, dict):
        return None
    out = {
        "version": _text(value, "version"),
        "hotkey": _text(value, "hotkey") or "right_option",
        "microphone": _text(value, "microphone") or "default",
        "phase": _text(value, "phase") or "idle",
        "key_present": value.get("key_present") is not False,
        "microphones": [m for m in value.get("microphones") or [] if isinstance(m, str) and m]
        if isinstance(value.get("microphones"), list) else [],
        "microphone_choices": [
            {"value": item["value"], "label": _text(item, "label") or item["value"]}
            for item in _dicts(value.get("microphone_choices")) if _text(item, "value")
        ],
        "failed_audio": failed_audio_rows(value.get("failed_audio")),
        "diagnostics": latency_rows(value.get("diagnostics")),
        "usage": value.get("usage") if isinstance(value.get("usage"), dict) else None,
    }
    cleanup = value.get("cleanup_mode")
    out["cleanup_mode"] = cleanup if cleanup in CLEANUP_MODES else "auto"
    language = value.get("language")
    out["language"] = language if isinstance(language, str) and language else "en-US"
    state = value.get("accessibility_state")
    out["accessibility_state"] = state if state in ("ok", "warn") else "unavailable"
    out["history"] = [
        {
            "text": _text(item, "text"),
            "raw": _text(item, "raw", _text(item, "text")),
            "created_at_ms": _whole(item.get("created_at_ms")),
            "edited_after_insert": bool(item.get("edited_after_insert")),
        }
        for item in _dicts(value.get("history"))
    ]
    learning = value.get("learning") if isinstance(value.get("learning"), dict) else {}
    out["learning"] = {
        "file": _text(learning, "file"),
        "confirmations": _whole(learning.get("confirmations"), 2) or 2,
        "error": _text(learning, "error"),
        "pairs": [
            {"misheard": item["misheard"], "corrected": item["corrected"],
             "active": item.get("active") is True, "count": _whole(item.get("count"))}
            for item in _dicts(learning.get("pairs"))
            if _text(item, "misheard") and _text(item, "corrected")
        ],
    }
    out["taught"] = [
        {"kind": item["kind"], "heard": _text(item, "heard"), "write": _text(item, "write")}
        for item in _dicts(value.get("taught"))
        if _listed_word(item.get("kind"), _text(item, "heard"), _text(item, "write"))
    ]
    prompts = value.get("prompts") if isinstance(value.get("prompts"), dict) else {}
    out["prompts"] = {
        "file": _text(prompts, "file"),
        "cap": _whole(prompts.get("cap"), 2048) or 2048,
        "error": _text(prompts, "error"),
        "profiles": [
            {"key": item["key"], "label": _text(item, "label") or item["key"].title(),
             "builtin": _text(item, "builtin"), "override": _text(item, "override") or None,
             "apps": [{"id": _text(app, "id"), "name": _text(app, "name") or app["id"],
                       "builtin": app.get("builtin") is True}
                      for app in _dicts(item.get("apps"))
                      if _text(app, "id") or _text(app, "name")]}
            for item in _dicts(prompts.get("profiles")) if item.get("key") in STYLE_KEYS
        ],
    }
    out["offline_models"] = [
        {"id": item["id"], "state": item["state"], "size": _text(item, "size")}
        for item in _dicts(value.get("offline_models"))
        if item.get("id") in MODEL_TITLES
        and item.get("state") in ("ready", "missing", "downloading")
    ]
    update = value.get("update")
    out["update"] = (
        {"version": update["version"], "url": _text(update, "url")}
        if isinstance(update, dict) and _text(update, "version") else None
    )
    return out


STAGES = (("hotkey_ms", "Hotkey"), ("audio_ms", "Finish audio"), ("stt_ms", "Transcribe"),
          ("cleanup_ms", "Clean up"), ("insert_ms", "Delivery"))
ROUTES = {"stream": "Streaming", "verified": "Stream + check", "batch": "Batch",
          "local": "On-device", "local_fallback": "Local fallback",
          "recovery": "Stream recovery", "none": "No request"}
OUTCOMES = {"inserted": "Typed", "inserted_local": "Typed, offline",
            "command": "Command", "manual_copy_fallback": "Saved to copy",
            "target_changed": "App changed", "superseded": "Replaced",
            "no_speech": "No speech", "no_samples": "No audio", "too_short": "Too short",
            "empty_text": "No text", "stt_failed": "Not transcribed",
            "audio_finalize_failed": "Audio failed", "cleanup_failed": "Cleanup failed",
            "insert_failed": "Not typed", "cancelled": "Cancelled"}
ERRORS = ("stt_failed", "audio_finalize_failed", "cleanup_failed", "insert_failed")
BACKGROUND = {"off": "Not run", "pending": "Running", "updated": "History updated",
              "unchanged": "Unchanged", "rejected": "Edit rejected",
              "failed": "Failed", "unavailable": "Unavailable", "superseded": "History changed"}


def failed_audio_rows(raw):
    """Kept failed recordings, newest first, with only the contract fields.

    Rows without a valid id are dropped: the id is the only thing the
    window ever sends back, so it must be one the runtime could have made.
    """
    rows = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        recording_id = item.get("id")
        if not isinstance(recording_id, str) or not FAILED_AUDIO_ID.match(recording_id):
            continue
        created = item.get("created_at_ms")
        duration = item.get("duration_ms")
        reason = item.get("reason")
        rows.append(
            {
                "id": recording_id,
                "created_at_ms": created
                if isinstance(created, int) and not isinstance(created, bool)
                else 0,
                "duration_ms": duration
                if isinstance(duration, int) and not isinstance(duration, bool) and duration >= 0
                else 0,
                "reason": reason if isinstance(reason, str) and reason else None,
                "retrying": item.get("retrying") is True,
            }
        )
    return rows


def latency_rows(raw):
    """Accept only content-free timings and known labels from the runtime."""
    rows = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        row = {}
        for field in ("generation", "released_ms", "recording_ms", "total_ms",
                      "hotkey_ms", "audio_ms", "stt_ms", "cleanup_ms", "insert_ms", "background_ms"):
            value = item.get(field)
            row[field] = value if type(value) is int and 0 <= value < 10**14 else None
        if any(row[k] is None for k in ("generation", "released_ms", "recording_ms", "total_ms", "audio_ms")):
            continue
        if sum(row[k] or 0 for k, _ in STAGES) != row["total_ms"]:
            continue
        for field, options in (("route", ROUTES), ("outcome", OUTCOMES), ("background", BACKGROUND)):
            value = item.get(field)
            row[field] = value if isinstance(value, str) and value in options else None
        rows.append(row)
        if len(rows) == 10:
            break
    return rows


def median_insert_ms(rows):
    values = [row["total_ms"] for row in rows
              if row["outcome"] in ("inserted", "inserted_local") and row["insert_ms"] is not None]
    return statistics.median(values) if values else None


def latency_label(ms):
    if ms is None:
        return "-"
    if ms < 1000:
        return f"{ms:g} ms"
    if ms >= 60000:
        return f"{ms / 60000:.1f} min"
    return f"{ms / 1000:.2f} s"


def _word(value, empty=False):
    """A trimmed word or phrase the runtime will accept, or None."""
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    if len(value) > WORD_LIMIT or (not value and not empty):
        return None
    return value


def _listed_word(kind, heard, write):
    """Whether a row Bolo listed can be named back to it. A saved fix may be
    long, span lines or write nothing; it still has to be removable."""
    if kind not in WORD_KINDS or not isinstance(heard, str) or not isinstance(write, str):
        return False
    return bool((kind == "term" or heard.strip()) and (kind == "replacement" or write.strip()))


def build_action(action, **values):
    """One request object, or None when a value is not one Bolo accepts."""
    request = {"type": "dashboard_action", "action": action}
    if action in PLAIN_ACTIONS:
        return request if not values else None
    if action in FAILED_AUDIO_ACTIONS:
        recording = values.get("id")
        if not isinstance(recording, str) or not FAILED_AUDIO_ID.match(recording):
            return None
    elif action == "save_settings":
        checks = {
            "hotkey": lambda v: v in KNOWN_HOTKEYS,
            "microphone": lambda v: isinstance(v, str) and bool(v.strip()),
            "cleanup_mode": lambda v: v in CLEANUP_MODES,
            "language": lambda v: v in LANGUAGE_TITLES,
        }
        if not values or not all(k in checks and checks[k](v) for k, v in values.items()):
            return None
    elif action == "remove_word":
        if not _listed_word(values.get("kind"), values.get("heard"), values.get("write")):
            return None
    elif action == "add_word":
        write, heard = _word(values.get("write")), _word(values.get("heard") or "", empty=True)
        if write is None or heard is None:
            return None
        values = dict(values, write=write, heard=heard)
    elif action == "bind_app":
        if not BUNDLE_ID.match(values.get("bundle_id") or ""):
            return None
        if values.get("profile") not in STYLE_KEYS or not _word(values.get("name")):
            return None
    elif action == "unbind_app":
        # An old pick may have only a name.
        if not _text(values, "bundle_id").strip() and not _text(values, "name").strip():
            return None
    elif action == "download_model":
        if values.get("model") not in MODEL_TITLES:
            return None
    else:
        return None
    request.update(values)
    return request


def emit_request(request, out=None):
    """Print one contract request line on stdout for the runtime."""
    stream = out if out is not None else sys.stdout
    stream.write(json.dumps(request) + "\n")
    stream.flush()


def copy_to_pasteboard(text, pasteboard=None):
    """Copy plain text to the macOS pasteboard; True on success.

    `pasteboard` is injectable so tests can prove the action without
    touching the real clipboard.
    """
    if not isinstance(text, str) or not text:
        return False
    if pasteboard is None:
        from AppKit import NSPasteboard

        pasteboard = NSPasteboard.generalPasteboard()
    pasteboard.clearContents()
    ok = pasteboard.setString_forType_(text, "public.utf8-plain-text")
    return bool(ok)


def microphone_choices(dashboard):
    """Dropdown (value, title) pairs for the microphone popup.

    Starts with the System Default choice; device rows come from the
    runtime's stable `microphone_choices` values so duplicate display
    names stay distinguishable. Older payloads without the field fall
    back to plain names. The current selection is always selectable so
    a disconnected saved device is never dropped from the list.
    """
    rows = [("default", "System default")]
    for choice in dashboard.get("microphone_choices") or []:
        if choice["value"] == "default":
            continue
        if any(value == choice["value"] for value, _ in rows):
            continue
        rows.append((choice["value"], choice["label"]))
    current = dashboard["microphone"]
    if current and current != "default":
        if not any(value == current for value, _ in rows):
            # Legacy plain-name payload or a current selection the new
            # list does not carry: keep it selectable, labeled by name.
            label = current
            for choice in dashboard.get("microphone_choices") or []:
                if choice["value"] == current:
                    label = choice["label"]
                    break
            rows.append((current, label))
    if len(rows) == 1 and dashboard["microphones"]:
        # No stable choices arrived: fall back to plain name values.
        for mic in dashboard["microphones"]:
            if mic == "default":
                continue
            rows.append((mic, mic))
    return rows


def _day_start(now_ms, days_ago=0):
    stamp = time.localtime(now_ms / 1000.0)
    return time.mktime((stamp.tm_year, stamp.tm_mon, stamp.tm_mday - days_ago,
                        0, 0, 0, 0, 0, -1)) * 1000


def day_label(created_at_ms, now_ms=None):
    """Today, Yesterday, the weekday for the last week, then the date."""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    if created_at_ms <= 0:
        return "Earlier"
    if created_at_ms >= _day_start(now_ms):
        return "Today"
    if created_at_ms >= _day_start(now_ms, 1):
        return "Yesterday"
    stamp = time.localtime(created_at_ms / 1000.0)
    if created_at_ms >= _day_start(now_ms, 6):
        return time.strftime("%A", stamp)
    same_year = stamp.tm_year == time.localtime(now_ms / 1000.0).tm_year
    return time.strftime("%B %-d" if same_year else "%B %-d, %Y", stamp)


def clock_label(created_at_ms):
    """The time in the Mac's own 12 or 24 hour style."""
    if created_at_ms <= 0:
        return ""
    from Foundation import NSDate, NSDateFormatter

    formatter = NSDateFormatter.alloc().init()
    formatter.setDateStyle_(0)
    formatter.setTimeStyle_(1)
    text = formatter.stringFromDate_(NSDate.dateWithTimeIntervalSince1970_(created_at_ms / 1000.0))
    # macOS puts a narrow no-break space before AM and PM.
    return str(text).replace("\u202f", " ")


def count_label(count, one, many=None):
    return "{0:,} {1}".format(count, one if count == 1 else many or one + "s")


def seconds_label(ms):
    return count_label(max(1, (_whole(ms) + 500) // 1000), "second")


def key_phrase(hotkey):
    """The dictation key inside a sentence: "right Option"."""
    names = {"left_option": "left Option", "right_option": "right Option",
             "right_control": "right Control", "right_shift": "right Shift",
             "fn": "fn", "caps_lock": "Caps Lock"}
    return names.get(hotkey) or str(hotkey).upper()


def key_cap_text(hotkey):
    """The dictation key as printed on a small keycap: "right option"."""
    return key_phrase(hotkey) if re.match(r"^f[0-9]+$", hotkey) else key_phrase(hotkey).lower()


def dictation_items(dashboard):
    """Dictations and kept recordings in one list, newest first."""
    items = [dict(row, kind="text", key="t{0}".format(row["created_at_ms"]))
             for row in dashboard["history"]]
    items += [dict(row, kind="failed", key="f" + row["id"]) for row in dashboard["failed_audio"]]
    return sorted(items, key=lambda row: -row["created_at_ms"])


def search_items(items, query):
    """Every word of the query must appear in the text or the raw words."""
    words = query.lower().split()
    if not words:
        return items
    return [row for row in items if row["kind"] == "text"
            and all(word in (row["text"] + " " + row["raw"]).lower() for word in words)]


def failure_text(reason):
    """(heading, body) for a recording that has no text yet."""
    saved = "Your recording is saved. Try again and Bolo puts the text here and on your clipboard."
    headings = {
        "Bolo could not reach the speech service.": "Bolo couldn\u2019t reach the speech service.",
        "Transcription failed.": "Bolo couldn\u2019t write this one down.",
    }
    return headings.get(reason, reason) or "Bolo couldn\u2019t write this one down.", saved


def word_rows(dashboard):
    """The Words table: what you taught Bolo, then what it learned."""
    rows = [{"heard": row["heard"], "write": row["write"], "note": "Added by you",
             "taught": row} for row in dashboard["taught"]]
    rows += [{"heard": pair["misheard"], "write": pair["corrected"],
              "note": count_label(pair["count"], "time") if pair["count"] else "",
              "pair": pair} for pair in dashboard["learning"]["pairs"] if pair["active"]]
    return rows


def suggestions(dashboard):
    return [pair for pair in dashboard["learning"]["pairs"] if not pair["active"]]


def usage_line(dashboard):
    """Real counts since tracking began; empty without them."""
    usage = dashboard.get("usage")
    if not usage:
        return ""
    started = _whole(usage.get("started_at_ms"))
    line = "{0}, {1}".format(count_label(_whole(usage.get("dictations")), "dictation"),
                             count_label(_whole(usage.get("words")), "word"))
    if started:
        line += time.strftime(" since %B %-d, %Y", time.localtime(started / 1000.0))
    return line


def text_scale(text):
    """Point size and line height for a dictation: short ones are read large."""
    words = len(text.split())
    if words <= 40:
        return 38.0, 42.6
    if words <= 110:
        return 27.0, 33.0
    return 20.0, 27.0



class Dashboard:
    """The window and everything it remembers between updates."""

    def __init__(self, payload, preview=False, dark=None):
        import AppKit

        import bolo_ui

        self.ui = bolo_ui
        self.preview = bool(preview)
        self.forced_dark = dark
        raw = payload.get("dashboard") if isinstance(payload, dict) else None
        self.data = validate_dashboard(raw if isinstance(raw, dict) else {})
        self.page = "dictations"
        self.selected = None
        self.follow_newest = True
        self.show_raw = False
        self.query = ""
        self.copied = None
        self.notes = {}
        self.word_draft = {"heard": "", "write": ""}
        self.style = "default"
        self.drafts = {}
        self.draft_timer = None
        self.capturing = False
        self.key_monitor = None
        self.replacing_key = False
        self.key_draft = ""
        self.checking_key = False
        self.emitter = emit_request
        self.pasteboard = None
        self.parts = {}

        self.app = AppKit.NSApplication.sharedApplication()
        self.app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
        self.app.finishLaunching()
        self.dark = self._is_dark(self.app) if dark is None else bool(dark)
        self.window, self.content = bolo_ui.window(
            (payload or {}).get("title") or "Bolo", WIDTH, HEIGHT, self.colors, dark=dark)
        self.window.setContentMinSize_(MIN_SIZE)
        if not self.preview:
            bolo_ui.edit_menu(self.app)
        self.content.on_appearance = self.appearance_changed
        items = dictation_items(self.data)
        self.selected = items[0]["key"] if items else None
        self.render()

    # ---- state ----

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

    def send(self, action, **values):
        request = build_action(action, **values)
        if request is None:
            return False
        self.emitter(request)
        return True

    def note(self, scope, text, ok=True):
        self.notes[scope] = (text, ok) if text else None

    def show(self, page):
        if page not in PAGES:
            return
        self.save_style()
        self.stop_capture()
        if page != self.page:
            self.notes.clear()
            self.replacing_key = False
        self.page = page
        self.render()

    def apply_update(self, value):
        """Take fresh facts without disturbing what the user is typing."""
        data = validate_dashboard(value)
        if data is None:
            return False
        previous, self.data = self.data, data
        items = dictation_items(data)
        keys = [row["key"] for row in items]
        if self.follow_newest or self.selected not in keys:
            newest = keys[0] if keys else None
            if newest != self.selected:
                self.show_raw, self.copied = False, None
            self.selected = newest
            self.follow_newest = True
        self.set_phase(data["phase"])
        first_run = bool(previous["history"] or previous["failed_audio"]) != bool(items)
        if self.page == "dictations" and not first_run:
            self._list()
            self._detail()
        elif self.page == "words":
            self._word_table()
        elif self.page == "styles":
            self._style_apps()
            self._style_footer()
        elif self.page == "settings" and (self.key_in_use() or self.capturing):
            pass
        else:
            self.render_page()
        if previous["hotkey"] != data["hotkey"]:
            self._sidebar()
        return True

    def apply_reply(self, reply):
        if not isinstance(reply, dict) or reply.get("type") != "dashboard_action_reply":
            return False
        ok = reply.get("ok") is True
        message = reply.get("message")
        if not isinstance(message, str) or not message:
            message = "Done." if ok else "That did not work."
        scope = reply.get("scope")
        scope = {"failed_audio": "dictations"}.get(scope, scope)
        if scope not in ("dictations", "words", "styles"):
            scope = "settings"
        # A change that worked shows on its own; only problems and answers
        # the page cannot show need a line of text.
        silent = ok and scope != "settings" or message in ("Updated.", "Opened.")
        self.note(scope, None if silent else message, ok)
        if isinstance(reply.get("dashboard"), dict):
            self.apply_update(reply["dashboard"])
        elif not (self.key_in_use() or self.capturing):
            self.render_page()
        if scope == self.page == "settings" and self.key_in_use() and not self.capturing:
            # The update above left the page alone; the answer still shows.
            self.render_page()
        return True

    def key_in_use(self):
        """Whether the API key field holds something a rebuild could disturb."""
        view = self.parts.get("key_field") if self.page == "settings" else None
        return self.replacing_key or self.checking_key or (
            view is not None and (bool(view.stringValue()) or view.currentEditor() is not None))

    def set_phase(self, phase):
        live = phase in LIVE_PHASES
        self.data["phase"] = phase if isinstance(phase, str) else "idle"
        key = self.parts.get("keycap")
        if key is not None:
            key.setLive_(live)
            self.parts["hold"].setAttributedStringValue_(self.ui.styled(
                "Listening" if live else "Hold to talk", self.ui.system_font(13),
                self.colors["soft"]))

    def activate(self, page=None):
        if page in PAGES:
            self.show(page)
        if self.preview:
            return False
        self.app.activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)
        return True

    def close(self):
        self.save_style()
        self.stop_capture()

    # ---- frame ----

    def render(self):
        self.ui.clear(self.content)
        size = self.content.bounds().size
        height = size.height
        ui = self.ui
        self.parts = {}
        side = ui.box(self.content, (0, 0, SIDEBAR_W, height), self.colors["side"],
                      pin=ui.HEIGHT_SIZABLE)
        body = ui.box(self.content, (SIDEBAR_W, 0, size.width - SIDEBAR_W, height),
                      self.colors["page"], pin=ui.WIDTH_SIZABLE | ui.HEIGHT_SIZABLE)
        self.parts["side"], self.parts["body"] = side, body
        self._sidebar()
        self.render_page()

    def _sidebar(self):
        ui, colors, side = self.ui, self.colors, self.parts["side"]
        ui.clear(side)
        height = side.bounds().size.height
        mark = ui.BoloMark.alloc().initWithFrame_(ui.NSMakeRect(24, 58, 30, 30))
        mark.colors = colors
        side.addSubview_(mark)
        ui.label(side, ui.styled("Bolo", bolo_brand.display_font(23, 700, 100), colors["ink"]),
                 63, 67, 100, wrap=False)
        current = "settings" if self.page == "speed" else self.page
        self.parts["nav"] = {}
        for index, (page, title, icon) in enumerate(NAV):
            chosen = page == current
            look = ui.make_look(
                face=colors["quiet"] if chosen else None, lip=colors["quiet_lip"], depth=2.0,
                radius=10.0, ink=colors["ink"], align="left", pad=12.0, gap=10.0,
                font=ui.system_font(14, ui.SEMIBOLD if chosen else ui.MEDIUM),
                icon=ui.symbol(icon, 13.5, colors["ink"]), icon_slot=18.0)
            view = ui.button(side, title, look, (16, 108 + index * 43, 172, 40),
                             lambda _, page=page: self.show(page))
            view.setAccessibilitySelected_(chosen)
            self.parts["nav"][page] = view
        self.parts["hold"] = ui.label(
            side, ui.styled("Listening", ui.system_font(13), colors["soft"]),
            18, height - 137, 170, wrap=False, pin=ui.PIN_BOTTOM)
        self.parts["keycap"] = ui.keycap(
            side, colors, self.data["hotkey"], (16, height - 108, 172, 84), ui.PIN_BOTTOM,
            name="Hold {0} to talk".format(key_phrase(self.data["hotkey"])))
        self.set_phase(self.data["phase"])

    def render_page(self):
        body = self.parts["body"]
        editor = self.parts["key_field"].currentEditor() if "key_field" in self.parts else None
        caret = editor.selectedRange() if editor is not None else None
        self.ui.clear(body)
        for name in list(self.parts):
            if name not in ("side", "body", "nav", "hold", "keycap"):
                del self.parts[name]
        getattr(self, "_page_" + self.page)(body)
        if caret is not None and "key_field" in self.parts:
            # The person was typing a key: put the cursor back.
            view = self.parts["key_field"]
            self.window.makeFirstResponder_(view)
            length = len(str(view.stringValue()))
            start = min(caret.location, length)
            if view.currentEditor() is not None:
                view.currentEditor().setSelectedRange_((start, min(caret.length, length - start)))

    def _heading(self, body, title):
        self.ui.label(body, self.ui.styled(
            title, bolo_brand.display_font(34, 650, 92), self.colors["ink"], tracking=-0.015),
            40, 48, 500, wrap=False)

    def _soft(self, parent, text, x, y, width=400, size=13.5, rgb=None, **options):
        return self.ui.label(parent, self.ui.styled(
            text, self.ui.system_font(size), rgb or self.colors["soft"]), x, y, width, **options)

    # ---- dictations ----

    def _page_dictations(self, body):
        ui, colors = self.ui, self.colors
        size = body.bounds().size
        if not dictation_items(self.data):
            # Laid out from the bottom up, so the heading sits on the text.
            hero = ui.box(body, (0, size.height - 420, size.width, 420),
                          pin=ui.PIN_BOTTOM | ui.WIDTH_SIZABLE)
            text = ui.styled(
                "Let go and Bolo types it where your cursor is. A copy stays here in case you "
                "need it again.", ui.system_font(16), colors["soft"], line_height=23.2)
            height = ui.text_size(text, 440)[1]
            top = 420 - 46 - height
            ui.label(hero, text, 48, top, 440)
            title = ui.styled("Hold {0} and say something".format(key_phrase(self.data["hotkey"])),
                              bolo_brand.display_font(76, 650, 90), colors["ink"],
                              tracking=-0.025, line_height=71.5)
            wide = ui.balanced_width(title, 640)
            tall = ui.text_size(title, wide)[1]
            self.parts["hero"] = ui.label(hero, title, 48, top - 20 - tall, wide)
            return
        column = ui.box(body, (0, 0, LIST_W, size.height), colors["list"], pin=ui.HEIGHT_SIZABLE)
        search = ui.field(column, colors, (16, 18, LIST_W - 32, 36), "Search",
                          "Search dictations", icon="magnifyingglass",
                          on_change=self.search, size=14)
        search.setStringValue_(self.query)
        self.parts["search"] = search
        self.parts["list"], self.parts["rows"] = ui.scroller(
            column, (0, 62, LIST_W, size.height - 62), ui.HEIGHT_SIZABLE)
        self.parts["detail"] = ui.box(
            body, (LIST_W, 0, size.width - LIST_W, size.height), colors["page"],
            pin=ui.WIDTH_SIZABLE | ui.HEIGHT_SIZABLE)
        self._list()
        self._detail()

    def search(self, query):
        self.query = query
        self._list()

    def _list(self):
        ui, colors, rows = self.ui, self.colors, self.parts["rows"]
        scroll = self.parts["list"]
        offset = scroll.contentView().bounds().origin.y
        ui.clear(rows)
        items = search_items(dictation_items(self.data), self.query)
        self.parts["row_views"] = {}
        y, day = 0.0, None
        now = int(time.time() * 1000)
        for row in items:
            label = day_label(row["created_at_ms"], now)
            if label != day:
                day = label
                y += 14
                ui.label(rows, ui.styled(day, ui.system_font(13, ui.SEMIBOLD), colors["soft"]),
                         20, y, 240, wrap=False)
                y += 25
            y += self._row(rows, row, y) + 3
        if not items:
            self._soft(rows, "Nothing matches that search.", 21, 22, 250, size=14)
        visible = scroll.contentSize().height
        rows.setFrameSize_((LIST_W, max(visible, y + 14)))
        scroll.contentView().scrollToPoint_((0, min(offset, max(0, y + 14 - visible))))
        scroll.reflectScrolledClipView_(scroll.contentView())

    def _row(self, parent, row, y):
        ui, colors = self.ui, self.colors
        failed = row["kind"] == "failed"
        if failed:
            text = "Trying again" if row["retrying"] else "Not transcribed, {0}".format(
                seconds_label(row["duration_ms"]))
        else:
            text = " ".join(row["text"].split()) or "Nothing was said"
        ink = colors["bad"] if failed else colors["ink"]
        body = ui.styled(text, ui.system_font(14), ink, line_height=18.5)
        lines = 1 if ui.text_size(body, 248)[1] < 30 else 2
        height = 9 + 16 + 2 + 18.5 * lines + 10
        when = ui.styled(clock_label(row["created_at_ms"]), ui.system_font(12.5), colors["soft"])
        chosen = row["key"] == self.selected

        def draw(view, width, face_height, down):
            when.drawAtPoint_((11, 9 + down))
            body.drawWithRect_options_context_(
                ui.NSMakeRect(11, 27 + down, width - 22, 18.5 * lines + 1),
                ui.AppKit.NSStringDrawingUsesLineFragmentOrigin
                | ui.AppKit.NSStringDrawingTruncatesLastVisibleLine, None)

        look = ui.make_look(face=colors["quiet"] if chosen else None, lip=colors["quiet_lip"],
                            depth=2.0, radius=10.0, draw=draw, move=self.move)
        view = ui.button(parent, text, look, (10, y, LIST_W - 20, height + 2),
                         lambda _, key=row["key"]: self.select(key),
                         label="{0}, {1}".format(when.string(), text))
        view.setAccessibilitySelected_(chosen)
        self.parts["row_views"][row["key"]] = view
        return height

    def select(self, key):
        items = dictation_items(self.data)
        if key not in [row["key"] for row in items]:
            return
        self.selected = key
        self.follow_newest = key == items[0]["key"]
        self.show_raw, self.copied = False, None
        self.notes.pop("dictations", None)
        for row_key, view in self.parts.get("row_views", {}).items():
            chosen = row_key == key
            view.look["face"] = self.colors["quiet"] if chosen else None
            view.setAccessibilitySelected_(chosen)
            view.setNeedsDisplay_(True)
        self._detail()

    def move(self, step):
        """Up and down arrows walk the list."""
        keys = list(self.parts["row_views"])
        index = keys.index(self.selected) + step if self.selected in keys else 0
        if 0 <= index < len(keys):
            self.select(keys[index])
            view = self.parts["row_views"][keys[index]]
            self.window.makeFirstResponder_(view)
            view.scrollRectToVisible_(view.bounds())

    def _detail(self):
        ui, colors, detail = self.ui, self.colors, self.parts["detail"]
        ui.clear(detail)
        row = next((r for r in dictation_items(self.data) if r["key"] == self.selected), None)
        if row is None:
            return
        size = detail.bounds().size
        width = size.width - 72
        when = "{0}, {1}".format(day_label(row["created_at_ms"]), clock_label(row["created_at_ms"]))
        bottom = size.height - 26 - 38
        if row["kind"] == "failed":
            self._soft(detail, when, 36, 32, 300, wrap=False)
            heading, text = failure_text(row["reason"])
            title = ui.label(detail, ui.styled(
                heading, bolo_brand.display_font(38, 520, 94), colors["ink"],
                tracking=-0.012, line_height=42.6), 36, 92, width)
            y = 92 + title.bolo_height + 14
            body = ui.label(detail, ui.styled(text, ui.system_font(15), colors["soft"],
                                              line_height=21.8), 36, y, min(width, 385))
            note = self.notes.get("dictations")
            if note:
                self._soft(detail, note[0], 36, y + body.bolo_height + 14, 350,
                           rgb=None if note[1] else colors["bad"])
            retry = ui.key_button(
                detail, "Trying again" if row["retrying"] else "Try again", colors, 36, bottom,
                lambda _: self.send("retry_failed_audio", id=row["id"]), height=38,
                pin=ui.PIN_BOTTOM)
            delete = ui.link(
                detail, "Delete recording", colors, 36 + retry.frame().size.width + 18,
                bottom + 2, lambda _: self.send("delete_failed_audio", id=row["id"]),
                rgb=colors["bad"], underline=False, pin=ui.PIN_BOTTOM)
            retry.setEnabled_(not row["retrying"])
            delete.setEnabled_(not row["retrying"])
            self.parts.update(retry=retry, delete=delete)
            return
        words = count_label(len(row["text"].split()), "word")
        self._version_toggle(detail, size.width - 36)
        room = self.parts["versions"][False].superview().frame().origin.x - 36 - 14
        self._soft(detail, "{0}, {1}".format(when, words), 36, 32, room, wrap=False,
                   pin=ui.WIDTH_SIZABLE)
        raw = self.show_raw
        text = row["raw"] if raw else row["text"]
        _, view = ui.text_area(detail, (36, 92, width, bottom - 24 - 92),
                               pin=ui.WIDTH_SIZABLE | ui.HEIGHT_SIZABLE)
        view.setEditable_(False)
        view.setTextContainerInset_((0, 0))
        view.textStorage().setAttributedString_(self._reading_text(text, raw))
        view.setAccessibilityLabel_("As you said it" if raw else "Cleaned up")
        self.parts["text"] = view
        copied = self.copied == (row["key"], raw)
        self.parts["copy"] = ui.key_button(
            detail, "Copied" if copied else "Copy", colors, 36, bottom, self.copy_text,
            height=38, width=104, pin=ui.PIN_BOTTOM)
        self.parts["fix"] = ui.link(detail, "Fix a misheard word", colors, 158, bottom + 2,
                                    self.fix_word, pin=ui.PIN_BOTTOM)

    def _reading_text(self, text, raw):
        ui, colors = self.ui, self.colors
        size, line = text_scale(text)
        normal = bolo_brand.display_font(size, 520, 94)
        string = ui.styled(text, normal, colors["ink"], tracking=-0.012,
                           line_height=line).mutableCopy()
        if raw:
            thin = bolo_brand.display_font(size, 200, 75)
            for match in re.finditer(r"[^\W\d_]+", text):
                if match.group().lower() in FILLERS:
                    # NSString counts UTF-16 units, Python counts code points.
                    start = len(text[:match.start()].encode("utf-16-le")) // 2
                    span = (start, len(match.group().encode("utf-16-le")) // 2)
                    string.addAttribute_value_range_(ui.AppKit.NSFontAttributeName, thin, span)
                    string.addAttribute_value_range_(
                        ui.AppKit.NSForegroundColorAttributeName, ui.color(colors["soft"]), span)
        return string

    def _segments(self, parent, options, current, call, x, y, height, pad, inset, font_size, face,
                  lip, right=None, pin=0, name=""):
        """A row of choices with the current one raised."""
        ui, colors = self.ui, self.colors
        depth = 2.0 if lip else 0.0
        looks = []
        for value, title in options:
            chosen = value == current
            look = ui.make_look(
                face=colors["quiet"] if chosen else None, lip=colors["quiet_lip"] if lip else None,
                depth=depth, radius=8.0 if lip else 7.0, ink=colors["ink"],
                font=ui.system_font(font_size, ui.SEMIBOLD if chosen and lip else ui.MEDIUM))
            bold = ui.styled(title, ui.system_font(font_size, ui.SEMIBOLD if lip else ui.MEDIUM),
                             colors["ink"])
            looks.append((value, title, look, ui.text_size(bold)[0] + 2 * pad))
        gap = inset - 1
        total = sum(item[3] for item in looks) + gap * (len(looks) - 1) + 2 * inset
        if right is not None:
            x = right - total
        holder = ui.box(parent, (x, y, total, height + 2 * inset + depth), face,
                        radius=12.0 if lip else 10.0, pin=pin)
        holder.setAccessibilityElement_(True)
        holder.setAccessibilityRole_(ui.AppKit.NSAccessibilityRadioGroupRole)
        holder.setAccessibilityLabel_(name)
        left, views = inset, {}
        for value, title, look, width in looks:
            view = ui.button(holder, title, look, (left, inset, width, height + depth),
                             lambda _, value=value: call(value))
            view.setAccessibilityRole_(ui.AppKit.NSAccessibilityRadioButtonRole)
            view.setAccessibilityValue_(1 if value == current else 0)
            views[value] = view
            left += width + gap
        return views

    def _version_toggle(self, parent, right):
        self.parts["versions"] = self._segments(
            parent, ((False, "Cleaned up"), (True, "As you said it")), self.show_raw,
            self.show_version, 0, 24, 28, 12, 3, 13, self.colors["chip"], False, right=right,
            pin=self.ui.PIN_RIGHT, name="Version")

    def show_version(self, raw):
        self.show_raw = bool(raw)
        self._detail()

    def copy_text(self, sender=None):
        row = next((r for r in dictation_items(self.data) if r["key"] == self.selected), None)
        if row is None or row["kind"] != "text":
            return
        if copy_to_pasteboard(row["raw"] if self.show_raw else row["text"], self.pasteboard):
            self.copied = (row["key"], self.show_raw)
            self.parts["copy"].setTitle_("Copied")
            self.parts["copy"].setNeedsDisplay_(True)

    def fix_word(self, sender=None):
        """Open Words with whatever is selected in the text filled in."""
        view = self.parts.get("text")
        heard = ""
        if view is not None and view.selectedRange().length:
            # Ranges count UTF-16 units, Python strings count code points.
            span = view.selectedRange()
            units = str(view.string()).encode("utf-16-le")
            chosen = units[2 * span.location:2 * (span.location + span.length)]
            heard = _word(chosen.decode("utf-16-le", "ignore")) or ""
        self.word_draft = {"heard": heard, "write": ""}
        self.show("words")
        target = self.parts["write" if heard else "heard"]
        self.window.makeFirstResponder_(target)

    # ---- words ----

    def _page_words(self, body):
        ui, colors = self.ui, self.colors
        size = body.bounds().size
        self._heading(body, "Words")
        width = self._word_width()
        for index, (name, title, example) in enumerate((
                ("heard", "When Bolo hears (optional)", "jason"), ("write", "Write", "JSON"))):
            x = 40 + index * (width + 14)
            self.parts[name + "_title"] = self._soft(body, title, x, 94, 200, size=13, wrap=False)
            view = ui.field(body, colors, (x, 119, width, 38), example, title,
                            on_change=lambda text, name=name: self.word_draft.update({name: text}),
                            on_enter=self.add_word)
            view.setStringValue_(self.word_draft[name])
            self.parts[name] = view
        self.parts["heard"].setNextKeyView_(self.parts["write"])
        self.parts["add"] = ui.key_button(body, "Add", colors, 40 + 2 * (width + 14), 119,
                                          self.add_word, height=36, width=76)
        self.parts["word_area"] = ui.box(body, (0, 164, size.width, size.height - 164),
                                         pin=ui.WIDTH_SIZABLE | ui.HEIGHT_SIZABLE)
        self._word_table()

    def _word_width(self):
        """Each of the two word fields, next to the Add button."""
        return (self.parts["body"].bounds().size.width - 80 - 28 - 76) / 2.0

    def resized(self):
        """Pages with columns follow the window; the others stretch by themselves."""
        if self.page == "speed":
            self.render_page()
        elif self.page == "words":
            width = self._word_width()
            for index, name in enumerate(("heard", "write")):
                x = 40 + index * (width + 14)
                self.parts[name + "_title"].setFrameOrigin_(
                    (x, self.parts[name + "_title"].frame().origin.y))
                box = self.parts[name].superview()
                box.setFrame_(self.ui.NSMakeRect(x, 119, width, 38))
            self.parts["add"].setFrameOrigin_((40 + 2 * (width + 14), 119))
            self._word_table()
        elif self.page == "styles":
            self._style_apps()

    def add_word(self, sender=None):
        for name in ("heard", "write"):
            self.word_draft[name] = str(self.parts[name].stringValue())
        write, heard = _word(self.word_draft["write"]), _word(self.word_draft["heard"], empty=True)
        if write is None:
            self.note("words", "Type what Bolo should write.", False)
            self.window.makeFirstResponder_(self.parts["write"])
        elif heard is None:
            self.note("words", "That is too long to match.", False)
        else:
            self.note("words", None)
            self.send("add_word", heard=heard, write=write)
            self.word_draft = {"heard": "", "write": ""}
            for name in ("heard", "write"):
                self.parts[name].setStringValue_("")
            self.window.makeFirstResponder_(self.parts["heard"])
        self._word_table()

    def _word_table(self):
        ui, colors, area = self.ui, self.colors, self.parts["word_area"]
        ui.clear(area)
        size = area.bounds().size
        width = size.width - 80
        y = 0.0
        problem = self.notes.get("words") or (
            (self.data["learning"]["error"], False) if self.data["learning"]["error"] else None)
        if problem:
            self._soft(area, problem[0], 40, 2, width, rgb=None if problem[1] else colors["bad"])
            y += 24
        waiting = suggestions(self.data)
        if waiting:
            pair = waiting[0]
            y += 17
            bar = ui.box(area, (40, y, width, 63), colors["side"], radius=13,
                         pin=ui.WIDTH_SIZABLE)
            font, bold = ui.system_font(14.5), ui.system_font(14.5, ui.SEMIBOLD)
            line = ui.styled("You changed ", font, colors["ink"]).mutableCopy()
            for text, face in ((pair["misheard"], bold), (" to ", font),
                               (pair["corrected"], bold), (". Do it every time?", font)):
                line.appendAttributedString_(ui.styled(text, face, colors["ink"]))
            yes = ui.key_button(bar, "Yes, always", colors, 0, 13,
                                lambda _: self.decide(pair, True), kind="quiet", pin=ui.PIN_RIGHT)
            left = width - 16 - yes.frame().size.width
            yes.setFrameOrigin_((left, 13))
            no = ui.link(bar, "No", colors, 0, 13, lambda _: self.decide(pair, False),
                         underline=False, pin=ui.PIN_RIGHT, right=left - 24)
            ui.label(bar, line, 18, 21, no.frame().origin.x - 34, wrap=False, pin=ui.WIDTH_SIZABLE)
            self.parts.update(yes=yes, no=no)
            y += 63
        y += 28
        rows = word_rows(self.data)
        if not rows:
            self._soft(area, "Add a word above, or make the same correction twice after Bolo "
                       "types and it shows up here.", 40, y, 420, size=14.5)
            return
        columns = (0.0, 0.36 * width, 0.70 * width)
        for x, title in zip(columns, ("Heard", "Bolo writes", "Corrected")):
            ui.label(area, ui.styled(title, ui.system_font(13, ui.MEDIUM), colors["soft"]),
                     40 + x, y, 200, wrap=False)
        y += 28
        _, table = ui.scroller(area, (0, y, size.width, size.height - y),
                               ui.WIDTH_SIZABLE | ui.HEIGHT_SIZABLE)
        self.parts["removes"] = []
        top = 0.0
        for row in rows:
            ui.rule(table, colors, 40, top, width)
            self._soft(table, row["heard"], 40, top + 15, columns[1] - 16, size=14.5, wrap=False)
            ui.label(table, ui.styled(row["write"], ui.system_font(14.5, ui.SEMIBOLD),
                                      colors["ink"]), 40 + columns[1], top + 15,
                     columns[2] - columns[1] - 16, wrap=False)
            self._soft(table, row["note"], 40 + columns[2], top + 15, 170, size=14.5, wrap=False)
            look = ui.make_look(icon=ui.symbol("xmark", 12, colors["soft"]), gap=0.0, radius=8.0)
            self.parts["removes"].append(ui.button(
                table, "", look, (40 + width - 34, top + 6, 34, 34),
                lambda _, row=row: self.remove_word(row), pin=ui.PIN_RIGHT,
                label="Remove {0}".format(row["write"] or row["heard"])))
            top += 46
        table.setFrameSize_((size.width, max(top + 20, size.height - y)))

    def remove_word(self, row):
        import app_window

        if "taught" in row:
            if not self.send("remove_word", **row["taught"]):
                self.note("words", "Bolo couldn\u2019t remove that. Try again.", False)
                self._word_table()
            return
        pair = row["pair"]
        done, error = app_window.update_learned_pair(
            self.data["learning"]["file"], pair["misheard"], pair["corrected"])
        self._pair_changed(pair, done, error, keep=False)

    def decide(self, pair, always):
        import app_window

        learning = self.data["learning"]
        done, error = app_window.update_learned_pair(
            learning["file"], pair["misheard"], pair["corrected"],
            learning["confirmations"] if always else None)
        self._pair_changed(pair, done, error, keep=always)

    def _pair_changed(self, pair, done, error, keep):
        if done and keep:
            pair["active"] = True
            pair["count"] = max(pair["count"], self.data["learning"]["confirmations"])
        elif done:
            self.data["learning"]["pairs"].remove(pair)
        self.note("words", error, False)
        self._word_table()

    # ---- styles ----

    def _profile(self):
        return next((p for p in self.data["prompts"]["profiles"] if p["key"] == self.style), None)

    def _page_styles(self, body):
        ui, colors = self.ui, self.colors
        size = body.bounds().size
        self._heading(body, "Styles")
        profiles = self.data["prompts"]["profiles"]
        if not profiles:
            self._soft(body, self.data["prompts"]["error"] or "Styles are not available right now.",
                       40, 94, 420, size=14.5)
            return
        self.parts["styles"] = self._segments(
            body, [(p["key"], p["label"]) for p in profiles], self.style, self.show_style,
            40, 92, 34, 18, 4, 14, colors["side"], True, name="Style")
        ui.label(body, ui.styled("Used in", ui.system_font(15, ui.SEMIBOLD), colors["ink"]),
                 40, 164, 200, wrap=False)
        self.parts["apps"] = ui.box(body, (40, 193, size.width - 80, 34), pin=ui.WIDTH_SIZABLE)
        used = self._style_apps()
        top = 193 + used + 28
        self.parts["prompt_title"] = ui.label(body, ui.styled("Instructions for the cleanup model",
                                                              ui.system_font(15, ui.SEMIBOLD),
                                                              colors["ink"]),
                                              40, top, 400, wrap=False)
        view = ui.editor(body, colors, (40, top + 29, size.width - 80, size.height - top - 29 - 78),
                         "Instructions for the cleanup model", line_height=23.2,
                         on_change=self.style_typed, pin=ui.WIDTH_SIZABLE | ui.HEIGHT_SIZABLE)
        profile = self._profile()
        view.setString_(self.drafts.get(self.style, profile["override"] or profile["builtin"]))
        self.parts["prompt"] = view
        self.parts["style_footer"] = ui.box(body, (40, size.height - 62, size.width - 80, 34),
                                            pin=ui.WIDTH_SIZABLE | ui.PIN_BOTTOM)
        self._style_footer()

    def show_style(self, key):
        self.save_style()
        self.style = key
        if self.drafts.get(key) is None:
            self.note("styles", None)
        self.render_page()

    def _style_apps(self):
        """Lay out the app chips; returns the height they needed."""
        holder, profile = self.parts.get("apps"), self._profile()
        if holder is None or profile is None:
            return 34.0
        ui, colors = self.ui, self.colors
        ui.clear(holder)
        width = holder.bounds().size.width
        x, y = 0.0, 0.0
        chips = [("Every other app", None)] if self.style == "default" else []
        chips += [(app["name"], None if app["builtin"] else app) for app in profile["apps"]
                  if not app["builtin"] or self.installed(app["id"])]
        self.parts["unbind"] = {}
        for title, app in chips:
            string = ui.styled(title, ui.system_font(14), colors["ink"])
            chip_width = ui.text_size(string)[0] + 26 + (20 if app else 0)
            if x and x + chip_width > width:
                x, y = 0.0, y + 42
            chip = ui.box(holder, (x, y, chip_width, 34), colors["chip"], radius=9)
            ui.label(chip, string, 13, 8, chip_width, wrap=False)
            if app:
                # An old pick may have only a name.
                named = {"bundle_id": app["id"]} if app["id"] else {"name": app["name"]}
                look = ui.make_look(icon=ui.symbol("xmark", 9.5, colors["soft"], ui.SEMIBOLD),
                                    gap=0.0, radius=8.0)
                self.parts["unbind"][app["id"] or app["name"]] = ui.button(
                    chip, "", look, (chip_width - 30, 2, 30, 30),
                    lambda _, named=named: self.send("unbind_app", **named),
                    label="Stop using this style in {0}".format(title))
            x += chip_width + 8
        if x and x + 110 > width:
            x, y = 0.0, y + 42
        self.parts["add_app"] = ui.link(holder, "Add an app", colors, x + (10 if x else 0), y,
                                        self.add_app)
        holder.setFrameSize_((width, y + 34))
        self._place_prompt(y + 34)
        return y + 34

    def _place_prompt(self, used):
        """Keep the instructions below the chips when those take another row."""
        if "prompt" not in self.parts:
            return
        top = 193 + used + 28
        title, box = self.parts["prompt_title"], self.parts["prompt"].bolo_box
        title.setFrameOrigin_((title.frame().origin.x, top))
        size = self.parts["body"].bounds().size
        box.setFrame_(self.ui.NSMakeRect(40, top + 29, size.width - 80,
                                         size.height - top - 29 - 78))

    @staticmethod
    def installed(bundle_id):
        from AppKit import NSWorkspace

        return NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(
            bundle_id) is not None

    def add_app(self, sender=None):
        from AppKit import NSOpenPanel
        from Foundation import NSURL

        panel = NSOpenPanel.openPanel()
        panel.setDirectoryURL_(NSURL.fileURLWithPath_("/Applications"))
        panel.setAllowedFileTypes_(["app"])
        panel.setPrompt_("Add")
        panel.setMessage_("Choose an app that should use this style")
        if panel.runModal() == 1 and panel.URL() is not None:
            self.bind_app(str(panel.URL().path()))

    def bind_app(self, path):
        from Foundation import NSBundle, NSFileManager

        bundle = NSBundle.bundleWithPath_(path)
        bundle_id = bundle.bundleIdentifier() if bundle is not None else None
        name = str(NSFileManager.defaultManager().displayNameAtPath_(path))
        name = name[:-4] if name.endswith(".app") else name
        if not bundle_id or not self.send("bind_app", bundle_id=str(bundle_id), name=name,
                                          profile=self.style):
            self.note("styles", "Bolo can\u2019t use that app.", False)
            self._style_footer()

    def style_typed(self, text):
        self.drafts[self.style] = text
        self.note("styles", None)
        self._style_footer()
        if self.preview:
            return
        from Foundation import NSTimer

        if self.draft_timer is not None:
            self.draft_timer.invalidate()
        self.draft_timer = NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
            0.7, False, lambda _: self.save_style())

    def save_style(self):
        """Write the typed instructions, if they changed."""
        import app_window

        if self.draft_timer is not None:
            self.draft_timer.invalidate()
            self.draft_timer = None
        profile, prompts = self._profile(), self.data["prompts"]
        text = self.drafts.get(self.style)
        if profile is None or text is None:
            return
        if text == (profile["override"] or profile["builtin"]):
            del self.drafts[self.style]
            return
        if text == profile["builtin"]:
            _, error = app_window.remove_prompt_override(prompts["file"], self.style)
            override = None
        else:
            error = app_window.validate_prompt_text(text, prompts["cap"]) \
                or app_window.save_prompt_override(prompts["file"], self.style, text)
            override = text
        if error is None:
            profile["override"] = override
            del self.drafts[self.style]
        self.note("styles", error or SAVED_LINE, error is None)
        self._style_footer()

    def reset_style(self, sender=None):
        import app_window

        profile = self._profile()
        _, error = app_window.remove_prompt_override(self.data["prompts"]["file"], self.style)
        if error is None:
            profile["override"] = None
            self.drafts.pop(self.style, None)
            self.parts["prompt"].setString_(profile["builtin"])
        self.note("styles", error or SAVED_LINE, error is None)
        self._style_footer()

    def _style_footer(self):
        holder, profile = self.parts.get("style_footer"), self._profile()
        if holder is None or profile is None:
            return
        ui, colors = self.ui, self.colors
        ui.clear(holder)
        width = holder.bounds().size.width
        note = self.notes.get("styles") or (
            (self.data["prompts"]["error"], False) if self.data["prompts"]["error"] else None)
        if note:
            self._soft(holder, note[0], 0, 8, width - 160, wrap=False,
                       rgb=None if note[1] else colors["bad"])
        if profile["override"]:
            self.parts["reset"] = ui.link(holder, "Reset to built-in", colors, 0, 0,
                                          self.reset_style, underline=False, pin=ui.PIN_RIGHT,
                                          right=width)

    # ---- settings ----

    def _setting(self, body, index, name, note=""):
        """One settings row; returns (top of the row, right edge)."""
        ui, colors = self.ui, self.colors
        width = body.bounds().size.width - 80
        y = 86 + index * 58
        if index:
            ui.rule(body, colors, 40, y - 1, width)
        title = ui.styled(name, ui.system_font(14.5, ui.SEMIBOLD), colors["ink"])
        ui.label(body, title, 40, y + (11 if note else 21), 330, wrap=False)
        if note:
            self._soft(body, note, 40, y + 31, 330, size=13, wrap=False)
        return y, 40 + width

    def _status(self, body, text, y, right):
        """A tick and a word at the right end of a settings row."""
        ui, colors = self.ui, self.colors
        string = ui.styled(text, ui.system_font(14), colors["ink"])
        width = ui.text_size(string)[0]
        ui.label(body, string, right - width, y + 20, width + 4, wrap=False, pin=ui.PIN_RIGHT)
        tick = ui.AppKit.NSImageView.alloc().initWithFrame_(
            ui.NSMakeRect(right - width - 26, y + 19, 18, 20))
        tick.setImage_(ui.symbol("checkmark", 11.5, colors["ink"], ui.MEDIUM))
        tick.setAutoresizingMask_(ui.PIN_RIGHT)
        tick.setAccessibilityElement_(False)
        body.addSubview_(tick)
        return right - width - 26

    def _page_settings(self, body):
        ui, colors, data = self.ui, self.colors, self.data
        size = body.bounds().size
        self._heading(body, "Settings")

        y, right = self._setting(body, 0, "Dictation key",
                                 "Press the key you want, or Esc to cancel" if self.capturing
                                 else "Click Change, then press the key you want")
        cap = "press a key" if self.capturing else key_cap_text(data["hotkey"])
        look = ui.key_look(colors, "quiet" if self.capturing else "key",
                           ink=colors["ink" if self.capturing else "key_ink"],
                           font=bolo_brand.display_font(16, 560, 100), depth=4.0, radius=10.0,
                           nudge=1.0)
        cap_width = ui.text_size(ui.styled(cap, look["font"], look["ink"]))[0] + 32
        self.parts["cap"] = ui.button(body, cap, look, (right - cap_width, y + 9, cap_width, 40),
                                      self.toggle_capture, ui.PIN_RIGHT,
                                      label="Dictation key, {0}".format(cap))
        self.parts["change"] = ui.link(body, "Cancel" if self.capturing else "Change", colors, 0,
                                       y + 11, self.toggle_capture, pin=ui.PIN_RIGHT,
                                       right=right - cap_width - 18)

        languages = list(LANGUAGE_TITLES.items())
        if data["language"] not in LANGUAGE_TITLES:
            languages.append((data["language"], data["language"]))
        for index, (name, options, field) in enumerate((
                ("Microphone", microphone_choices(data), "microphone"),
                ("Language", languages, "language"),
                ("Cleanup", list(CLEANUP_TITLES.items()), "cleanup_mode")), 1):
            y, right = self._setting(body, index, name)
            self.parts[field] = ui.select(
                body, colors, (right - 236, y + 11, 236, 36), name, options, data[field],
                lambda value, field=field: self.change(field, value), ui.PIN_RIGHT)

        y, right = self._setting(body, 4, "Telnyx API key", "Turns your speech into text")
        if self.replacing_key or not data["key_present"]:
            save = ui.key_button(body, "Checking" if self.checking_key else "Save", colors, 0,
                                 y + 11, self.save_key, height=34, width=84, pin=ui.PIN_RIGHT)
            save.setFrameOrigin_((right - 84, y + 11))
            save.setEnabled_(not self.checking_key)
            view = ui.field(body, colors, (right - 84 - 12 - 270, y + 11, 270, 36),
                            "Paste your key", "Telnyx API key", secure=True,
                            on_change=self.key_typed, on_enter=self.save_key, pin=ui.PIN_RIGHT, size=13.5)
            view.setStringValue_(self.key_draft)
            self.parts.update(key_field=view, key_save=save)
            if self.replacing_key:
                self.parts["key_cancel"] = ui.link(
                    body, "Cancel", colors, 0, y + 12, self.toggle_key, pin=ui.PIN_RIGHT,
                    right=right - 84 - 12 - 270 - 16)
        else:
            replace = ui.link(body, "Replace", colors, 0, y + 12, self.toggle_key,
                              pin=ui.PIN_RIGHT, right=right)
            self._status(body, "Connected", y, replace.frame().origin.x - 16)
            self.parts["key_replace"] = replace

        y, right = self._setting(body, 5, "Offline model", "Takes over when Telnyx can\u2019t be reached")
        self._models(body, y, right)

        y, right = self._setting(body, 6, "Mac permissions", "Microphone and Accessibility")
        self._permissions(body, y, right)

        note = self.notes.get("settings")
        if note:
            self._soft(body, note[0], 40, size.height - 88, size.width - 80,
                       rgb=None if note[1] else colors["bad"], pin=ui.PIN_BOTTOM)
        bottom = size.height - 62
        self._soft(body, "Bolo " + data["version"] if data["version"] else "Bolo", 40, bottom + 8,
                   200, wrap=False, pin=ui.PIN_BOTTOM)
        update = data["update"]
        title = "Get Bolo " + update["version"] if update else "Check for updates"
        check = ui.link(body, title, colors, 0, bottom, self.check_updates, underline=False,
                        pin=ui.PIN_RIGHT | ui.PIN_BOTTOM, right=size.width - 40,
                        rgb=colors["ink"] if update else None)
        speed = ui.link(body, "Speed and errors", colors, 0, bottom, lambda _: self.show("speed"),
                        underline=False, pin=ui.PIN_RIGHT | ui.PIN_BOTTOM,
                        right=check.frame().origin.x - 28)
        self.parts.update(check=check, speed=speed)

    def _models(self, body, y, right):
        ui, colors = self.ui, self.colors
        models = self.data["offline_models"]
        missing = [m for m in models if m["state"] == "missing"]
        ready = [MODEL_TITLES[m["id"]] for m in models if m["state"] == "ready"]
        if any(m["state"] == "downloading" for m in models):
            busy = next(m for m in models if m["state"] == "downloading")
            text = "Downloading {0}".format(MODEL_TITLES[busy["id"]])
            width = ui.text_size(ui.styled(text, ui.system_font(14), colors["ink"]))[0]
            self._soft(body, text, right - width, y + 20, width + 4, size=14, wrap=False,
                       pin=ui.PIN_RIGHT)
            return
        if missing:
            look = ui.key_look(colors, "quiet", depth=2.0, edge=colors["rule"])
            title = "Add another" if ready else "Download"
            width = ui.text_size(ui.styled(title, look["font"], look["ink"]))[0] + 32
            self.parts["download"] = ui.button(
                body, title, look, (right - width, y + 11, width, 36),
                lambda sender: self.choose_model(sender, missing), ui.PIN_RIGHT)
            right -= width + 16
        if ready:
            self._status(body, " and ".join(ready), y, right)

    def choose_model(self, sender, missing):
        from AppKit import NSMenu, NSMenuItem

        if self.preview:
            return
        menu = NSMenu.alloc().init()
        for model in missing:
            title = MODEL_TITLES[model["id"]]
            if model["size"]:
                title += ", " + model["size"]
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, None, "")
            target = self.ui.BoloTarget.alloc().init()
            target.call = lambda _, model=model["id"]: self.send("download_model", model=model)
            item.setTarget_(target)
            item.setAction_("fire:")
            item.setRepresentedObject_(target)  # a menu item does not retain its target
            menu.addItem_(item)
        menu.popUpMenuPositioningItem_atLocation_inView_(
            None, (0, sender.bounds().size.height + 4), sender)

    @staticmethod
    def microphone_allowed():
        """True, False, or None before macOS has asked."""
        import objc

        try:
            space = {}
            objc.loadBundle("AVFoundation", space,
                            "/System/Library/Frameworks/AVFoundation.framework")
            status = objc.lookUpClass("AVCaptureDevice").authorizationStatusForMediaType_("soun")
        except Exception:
            return None
        return {3: True, 1: False, 2: False}.get(int(status))

    def _permissions(self, body, y, right):
        ui, colors = self.ui, self.colors
        microphone = True if self.preview else self.microphone_allowed()
        accessibility = self.data["accessibility_state"] == "ok"
        if accessibility and microphone is not False:
            self._status(body, "Both allowed" if microphone else "Allowed", y, right)
            return
        if not accessibility:
            # "unavailable" means the check itself fails; the same request repairs it.
            title = ("Allow" if self.data["accessibility_state"] == "warn" else "Fix") \
                + " Accessibility"
            call = lambda _: self.send("fix_accessibility")
        else:
            title, call = "Allow the microphone", self.open_microphone_settings
        look = ui.key_look(colors)
        width = ui.text_size(ui.styled(title, look["font"], look["ink"]))[0] + 32
        self.parts["allow"] = ui.button(body, title, look, (right - width, y + 10, width, 37),
                                        call, ui.PIN_RIGHT)

    @staticmethod
    def open_microphone_settings(sender=None):
        import subprocess

        subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security"
                          "?Privacy_Microphone"])

    def change(self, field, value):
        self.note("settings", None)
        if self.send("save_settings", **{field: value}):
            self.data[field] = value

    def toggle_capture(self, sender=None):
        if self.capturing:
            self.stop_capture()
        else:
            self.capturing = True
            self.note("settings", None)
            if not self.preview:
                import AppKit

                self.key_monitor = AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                    AppKit.NSEventMaskKeyDown | AppKit.NSEventMaskFlagsChanged, self._captured)
        self.render_page()

    def stop_capture(self):
        self.capturing = False
        if self.key_monitor is not None:
            import AppKit

            AppKit.NSEvent.removeMonitor_(self.key_monitor)
            self.key_monitor = None

    def _captured(self, event):
        self.capture_key(int(event.keyCode()))
        return None

    def capture_key(self, code):
        """Take one pressed key while Change is waiting for it."""
        if not self.capturing:
            return
        hotkey = HOTKEY_CODES.get(code)
        if code != 53 and hotkey is None:
            self.note("settings", "Use an Option key, right Control, right Shift, fn, Caps Lock "
                      "or an F key.", False)
            self.render_page()
            return
        self.stop_capture()
        self.note("settings", None)
        if hotkey is not None and hotkey != self.data["hotkey"]:
            self.change("hotkey", hotkey)
            self._sidebar()
        self.render_page()

    def key_typed(self, text):
        self.key_draft = text

    def toggle_key(self, sender=None):
        self.replacing_key = not self.replacing_key
        self.key_draft = ""
        self.note("settings", None)
        self.render_page()
        if self.replacing_key:
            self.window.makeFirstResponder_(self.parts["key_field"])

    def save_key(self, sender=None):
        """Check the key with Telnyx off the main thread, then restart Bolo."""
        import threading

        import app_window

        if self.checking_key:
            return
        self.key_draft = str(self.parts["key_field"].stringValue()).strip()
        if not self.key_draft:
            self.note("settings", "Paste your Telnyx API key first.", False)
            self.render_page()
            return
        self.checking_key = True
        self.note("settings", None)
        self.render_page()
        key = self.key_draft

        def work():
            verdict = app_window.validate_and_save_key(key)
            self.on_main(lambda: self.key_checked(*verdict))

        threading.Thread(target=work, daemon=True).start()

    def on_main(self, call):
        from Foundation import NSOperationQueue

        NSOperationQueue.mainQueue().addOperationWithBlock_(call)

    def key_checked(self, verdict, detail):
        self.checking_key = False
        if verdict == "valid":
            self.key_draft = ""
            self.replacing_key = False
            self.data["key_present"] = True
            self.note("settings", "Key saved. Restarting Bolo.")
            self.send("restart")
        else:
            self.note("settings", detail, False)
        if self.page == "settings":
            self.render_page()

    def check_updates(self, sender=None):
        update = self.data["update"]
        if update and update["url"].startswith("https://github.com/"):
            import subprocess

            subprocess.Popen(["open", update["url"]])
        else:
            self.send("check_updates")

    # ---- speed and errors ----

    def _page_speed(self, body):
        ui, colors, data = self.ui, self.colors, self.data
        size = body.bounds().size
        width = size.width - 80
        self._heading(body, "Speed and errors")
        self.parts["back"] = ui.link(body, "Back to Settings", colors, 0, 32,
                                     lambda _: self.show("settings"), pin=ui.PIN_RIGHT,
                                     right=size.width - 40)
        rows = data["diagnostics"]
        y = 86.0
        median = median_insert_ms(rows)
        if median is not None:
            self._soft(body, "Usual time from letting go to typed: {0}".format(
                latency_label(median)), 40, y, width, size=14.5, rgb=colors["ink"], wrap=False)
            y += 36
        if rows:
            fit = min(1.0, width / 756.0)
            columns = [(x * fit, title) for x, title in (
                (0, "When"), (96, "Result"), (232, "Finish audio"), (346, "Transcribe"),
                (452, "Clean up"), (546, "Type"), (640, "Total"))]
            for x, title in columns:
                ui.label(body, ui.styled(title, ui.system_font(13, ui.MEDIUM), colors["soft"]),
                         40 + x, y, 90, wrap=False)
            y += 27
            for row in rows:
                ui.rule(body, colors, 40, y, width)
                cells = (clock_label(row["released_ms"]), OUTCOMES.get(row["outcome"], "-"),
                         latency_label(row["audio_ms"]), latency_label(row["stt_ms"]),
                         latency_label(row["cleanup_ms"]), latency_label(row["insert_ms"]),
                         latency_label(row["total_ms"]))
                for index, ((x, _), cell) in enumerate(zip(columns, cells)):
                    rgb = colors["bad"] if index == 1 and row["outcome"] in ERRORS \
                        else colors["ink"] if index in (1, 6) else colors["soft"]
                    self._soft(body, cell, 40 + x, y + 9, 126 if index == 1 else 90, size=14, rgb=rgb, wrap=False)
                y += 38
        else:
            self._soft(body, "Nothing dictated since Bolo started.", 40, y, width, size=14.5)
        note = self.notes.get("settings")
        if note:
            self._soft(body, note[0], 40, size.height - 88, width,
                       rgb=None if note[1] else colors["bad"], pin=ui.PIN_BOTTOM)
        bottom = size.height - 62
        right = size.width - 40
        for name, title, action in (("log", "Open the log", "open_log"),
                                    ("health", "Check Bolo", "health_check"),
                                    ("setup", "Set up again", "open_setup")):
            view = ui.link(body, title, colors, 0, bottom,
                           lambda _, action=action: self.send(action), underline=False,
                           pin=ui.PIN_RIGHT | ui.PIN_BOTTOM, right=right)
            self.parts[name] = view
            right = view.frame().origin.x - 24
        self._soft(body, usage_line(data), 40, bottom + 8, right - 40, wrap=False,
                   pin=ui.PIN_BOTTOM)


def build_dashboard_ui(payload, preview=False, dark=None):
    """Build the window. `preview` never shows it or takes focus."""
    import app_window

    view = Dashboard(payload, preview=preview, dark=dark)
    delegate = app_window.window_delegate(view.close, view.resized)
    view.delegate = delegate
    view.window.setDelegate_(delegate)
    if not preview:
        view.activate()
    return {"window": view.window, "content": view.content, "app": view.app,
            "dashboard": view, "preview": bool(preview)}
