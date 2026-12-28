"""Regression tests for the native AppKit dashboard.

Every AppKit test runs in preview mode: the window is never ordered
front and the app never activates, so nothing steals focus. Emission is
captured with a stub emitter and the clipboard with a fake pasteboard,
so no real clipboard, marker, or env file is touched.
"""

import json
import time

import pytest

import app_window
import dashboard_window


def fixture_dashboard(history=None, **overrides):
    """Synthetic contract payload for previews and tests."""
    base = {
        "version": "1.9.0",
        "usage": {
            "dictations": 244,
            "words": 15230,
            "recording_ms": 9000000,
            "started_at_ms": 1732968000000,
        },
        "hotkey": "right_option",
        "microphone": "default",
        "microphones": ["MacBook Pro Microphone"],
        "cleanup_mode": "auto",
        "accessibility_state": "ok",
        "provider": "Deepgram",
        "history_limit": 10,
        "saved_dictations": 3,
        "saved_words": 57,
        "learned_words_count": 2,
        "history": history
        if history is not None
        else [
            {
                "text": "Meeting notes for the design review.",
                "raw": "meeting notes for the design review",
                "created_at_ms": 1700000000000,
                "edited_after_insert": True,
            }
        ],
    }
    base.update(overrides)
    return base


def fixture_payload(dashboard=None):
    return {
        "mode": "dashboard",
        "title": "Bolo",
        "write_marker": False,
        "dashboard": dashboard if dashboard is not None else fixture_dashboard(),
    }


def build(dashboard=None, dark=False):
    return dashboard_window.build_dashboard_ui(
        fixture_payload(dashboard), preview=True, dark=dark
    )


def timing(generation, **overrides):
    sample = dict(generation=generation, released_ms=1700000000000, recording_ms=13500,
                  audio_ms=240, stt_ms=422, cleanup_ms=8, insert_ms=80, total_ms=750,
                  outcome="inserted", route="stream", background="pending", background_ms=None)
    sample.update(overrides)
    return sample


def test_diagnostics_exclude_non_inserts_and_drop_unexpected_fields():
    samples = [
        timing(5, route="local", outcome="inserted_local", stt_ms=222, total_ms=550),
        timing(4, outcome="stt_failed", stt_ms=4000, cleanup_ms=None, insert_ms=None, total_ms=4240),
        timing(3, outcome="manual_copy_fallback"),
        timing(2, outcome="command"),
        timing(1, background="updated", background_ms=4500, text="private words"),
    ]
    rows = dashboard_window.latency_rows(samples)
    assert len(rows) == 5 and "private words" not in json.dumps(rows)
    assert dashboard_window.median_insert_ms(rows) == 650
    assert dashboard_window.median_insert_ms(rows[1:4]) is None
    assert dashboard_window.latency_rows([timing(0, audio_ms=True), timing(1, total_ms=1)]) == []
    assert dashboard_window.validate_dashboard({})["diagnostics"] == []
    cancelled = dashboard_window.latency_rows([timing(6, outcome="cancelled")])
    assert cancelled[0]["outcome"] == "cancelled"
    assert dashboard_window.OUTCOMES["cancelled"] == "Cancelled"
    timed = dashboard_window.latency_rows([timing(2, hotkey_ms=61, total_ms=811)])
    assert timed[0]["hotkey_ms"] == 61
    assert dashboard_window.median_insert_ms(timed) == 811


class FakePasteboard:
    """A pasteboard stub capturing one plain-text write."""

    def __init__(self):
        self.cleared = 0
        self.written = None

    def clearContents(self):
        self.cleared += 1

    def setString_forType_(self, text, type_):
        self.written = (text, type_)
        return True


def test_validate_dashboard_keeps_only_contract_fields():
    entry = {
        "text": "hello",
        "raw": "hello ",
        "created_at_ms": 5,
        "edited_after_insert": True,
        "leaked_path": "/Users/x/.bolo/secret",
    }
    validated = dashboard_window.validate_dashboard({"history": [entry]})
    assert validated["history"] == [
        {"text": "hello", "raw": "hello ", "created_at_ms": 5, "edited_after_insert": True}
    ]


def test_emit_request_writes_one_json_line(capsys):
    dashboard_window.emit_request(dashboard_window.build_action("refresh"))
    line = capsys.readouterr().out.strip()
    assert json.loads(line) == {"type": "dashboard_action", "action": "refresh"}


def test_copy_uses_plain_text_pasteboard():
    board = FakePasteboard()
    assert dashboard_window.copy_to_pasteboard("hello there", pasteboard=board)
    assert board.written == ("hello there", "public.utf8-plain-text")
    assert board.cleared == 1
    assert not dashboard_window.copy_to_pasteboard("", pasteboard=board)


def test_known_hotkeys_include_right_control_and_function_keys():
    for key in ("right_control", "f1", "f10", "f19"):
        assert key in dashboard_window.KNOWN_HOTKEYS


def test_build_action_accepts_stable_microphone_values():
    request = dashboard_window.build_action(
        "save_settings", hotkey="right_option", microphone="uid:st-2",
        cleanup_mode="auto",
    )
    assert request["microphone"] == "uid:st-2"
    # name: values pass too, and unknown shapes still fail.
    ok = dashboard_window.build_action(
        "save_settings", hotkey="right_option", microphone="name:Studio Mic",
        cleanup_mode="auto",
    )
    assert ok["microphone"] == "name:Studio Mic"
    assert (
        dashboard_window.build_action(
            "save_settings", hotkey="right_option", microphone="   ",
            cleanup_mode="auto",
        )
        is None
    )


def failed_row(recording_id="1800000000000", **overrides):
    row = {
        "id": recording_id,
        "created_at_ms": 1800000000000,
        "duration_ms": 12400,
        "reason": "The speech service timed out.",
        "retrying": False,
    }
    row.update(overrides)
    return row


def test_validate_dashboard_keeps_only_valid_failed_recordings():
    dashboard = dashboard_window.validate_dashboard(fixture_dashboard(failed_audio=[
        failed_row(),
        failed_row("1800000000000-2", reason="", retrying=True, path="/Users/x"),
        failed_row("../../env"),
        {"id": 5},
        "junk",
    ]))
    rows = dashboard["failed_audio"]
    assert [row["id"] for row in rows] == ["1800000000000", "1800000000000-2"]
    assert rows[0]["reason"] == "The speech service timed out."
    assert rows[1]["reason"] is None and rows[1]["retrying"] is True
    assert "path" not in rows[1]
    # Older runtimes send no failed_audio at all.
    assert dashboard_window.validate_dashboard(fixture_dashboard())["failed_audio"] == []


# ---- pure helpers ----


def test_validate_dashboard_fills_safe_defaults():
    data = dashboard_window.validate_dashboard({})
    assert data["hotkey"] == "right_option"
    assert data["cleanup_mode"] == "auto" and data["language"] == "en-US"
    assert data["phase"] == "idle" and data["accessibility_state"] == "unavailable"
    assert data["history"] == [] and data["taught"] == [] and data["update"] is None
    assert data["learning"]["pairs"] == [] and data["prompts"]["profiles"] == []
    assert dashboard_window.validate_dashboard([]) is None
    # One bad field never breaks the others.
    data = dashboard_window.validate_dashboard({
        "microphones": 4, "history": "x", "cleanup_mode": "loud", "usage": [],
        "learning": {"pairs": [{"misheard": "a"}, 5]}, "taught": [{"kind": "??", "write": "x"}],
        "offline_models": [{"id": "klingon", "state": "ready"}], "update": {"url": "x"},
        "version": "2"})
    assert data["version"] == "2" and data["microphones"] == [] and data["usage"] is None
    assert data["learning"]["pairs"] == [] and data["taught"] == []
    assert data["offline_models"] == [] and data["update"] is None


def test_build_action_checks_every_value():
    build = dashboard_window.build_action
    assert build("save_settings", language="en-IN") == {
        "type": "dashboard_action", "action": "save_settings", "language": "en-IN"}
    assert build("save_settings") is None
    assert build("save_settings", hotkey="spacebar") is None
    assert build("save_settings", history_limit=10) is None
    assert build("add_word", heard=" jay  son ", write=" JSON ") == {
        "type": "dashboard_action", "action": "add_word", "heard": "jay son", "write": "JSON"}
    assert build("add_word", heard="jason", write="  ") is None
    assert build("add_word", heard="", write="x" * 201) is None
    assert build("remove_word", kind="term", heard="", write="JSON")["kind"] == "term"
    assert build("remove_word", kind="other", heard="", write="JSON") is None
    assert build("bind_app", bundle_id="com.apple.mail", name="Mail", profile="email")
    assert build("bind_app", bundle_id="com.apple.mail", name="Mail", profile="poem") is None
    assert build("unbind_app") is None and build("unbind_app", bundle_id=" ", name="") is None
    assert build("unbind_app", name="Old App")["name"] == "Old App"
    assert build("download_model", model="english") and build("download_model", model="x") is None
    assert build("open_log") and build("open_log", path="/etc/passwd") is None
    assert build("erase_disk") is None


def test_failed_audio_actions_carry_only_a_valid_id():
    build = dashboard_window.build_action
    assert build("retry_failed_audio", id="1800000000000-2") == {
        "type": "dashboard_action", "action": "retry_failed_audio", "id": "1800000000000-2"}
    for bad in ("../../env", "", None, 5, "18; rm"):
        assert build("delete_failed_audio", id=bad) is None


def test_day_labels():
    now = int(time.mktime((2026, 12, 9, 15, 0, 0, 0, 0, -1)) * 1000)
    day = 86400000
    assert dashboard_window.day_label(now - 1000, now) == "Today"
    assert dashboard_window.day_label(now - day, now) == "Yesterday"
    assert dashboard_window.day_label(now - 3 * day, now) == "Sunday"
    assert dashboard_window.day_label(now - 30 * day, now) == "November 9"
    assert dashboard_window.day_label(now - 365 * day, now) == "December 9, 2025"
    assert dashboard_window.day_label(0, now) == "Earlier"


def test_usage_line_reports_only_real_counts():
    line = dashboard_window.usage_line(fixture_dashboard())
    assert line.startswith("244 dictations, 15,230 words since November ")
    assert dashboard_window.usage_line({"usage": None}) == ""
    assert dashboard_window.usage_line({"usage": {"dictations": 1, "words": True}}) \
        == "1 dictation, 0 words"


def test_microphone_choices():
    choices = [{"value": "default", "label": "x"}, {"value": "uid:1", "label": "Mic"},
               {"value": "uid:2", "label": "Mic (2)"}, {"value": "uid:1", "label": "again"}]
    data = dashboard_window.validate_dashboard(fixture_dashboard(microphone_choices=choices))
    assert dashboard_window.microphone_choices(data) == [
        ("default", "System default"), ("uid:1", "Mic"), ("uid:2", "Mic (2)")]
    # A saved microphone that is unplugged stays selectable.
    data["microphone"] = "name:Studio"
    assert ("name:Studio", "name:Studio") in dashboard_window.microphone_choices(data)
    # Older runtimes send plain names only.
    data = dashboard_window.validate_dashboard(fixture_dashboard())
    assert dashboard_window.microphone_choices(data)[1][1] == "MacBook Pro Microphone"


def test_search_matches_every_word_in_text_or_raw():
    items = dashboard_window.dictation_items(dashboard_window.validate_dashboard(
        fixture_dashboard(failed_audio=[failed_row()])))
    assert len(items) == 2 and items[0]["kind"] == "failed"
    assert dashboard_window.search_items(items, "") == items
    assert len(dashboard_window.search_items(items, "review DESIGN")) == 1
    assert dashboard_window.search_items(items, "design lunch") == []


# ---- the window ----


def words_payload(tmp_path, pairs):
    path = tmp_path / "learned.json"
    path.write_text(json.dumps({"corrections": {
        heard: {"corrected": write, "count": count, "last_used": 1}
        for heard, write, count in pairs}}))
    return path, {"file": str(path), "confirmations": 2, "pairs": [
        {"misheard": heard, "corrected": write, "count": count, "active": count >= 2}
        for heard, write, count in pairs]}


def prompts_payload(tmp_path, **override):
    return {"file": str(tmp_path / "prompts.json"), "cap": 2048, "profiles": [
        dict({"key": key, "label": key.title(), "builtin": "Built in " + key, "apps": []},
             **(override if key == "email" else {}))
        for key in ("default", "email", "chat", "notes")]}


def open_view(page="dictations", dashboard=None, **changes):
    pytest.importorskip("AppKit")
    ui = build(dashboard or fixture_dashboard(**changes))
    view = ui["dashboard"]
    view.sent = []
    view.emitter = view.sent.append
    view.installed = lambda bundle: True
    view.show(page)
    return view


def texts(view):
    from AppKit import NSTextField

    out = [str(view.stringValue())] if isinstance(view, NSTextField) else []
    for child in view.subviews():
        out += texts(child)
    return out


def click(view, name):
    view.parts[name].performClick_(None)


def test_window_is_built_without_showing_or_taking_focus():
    pytest.importorskip("AppKit")
    ui = build()
    assert ui["preview"] is True
    assert not ui["window"].isVisible()
    assert ui["dashboard"].activate() is False
    assert not ui["window"].isVisible()


@pytest.mark.parametrize("dark", (False, True))
@pytest.mark.parametrize("page", dashboard_window.PAGES)
def test_every_page_stays_inside_the_window_at_every_size(page, dark, tmp_path):
    pytest.importorskip("AppKit")
    _, learning = words_payload(tmp_path, [("bow low", "Bolo", 1), ("tell nix", "Telnyx", 3)])
    ui = build(fixture_dashboard(
        learning=learning, prompts=prompts_payload(tmp_path), failed_audio=[failed_row()],
        diagnostics=[timing(i) for i in range(10)]), dark=dark)
    view = ui["dashboard"]
    view.show(page)
    for size in ((1040, 680), dashboard_window.MIN_SIZE, (1500, 1000)):
        view.window.setContentSize_(size)
        body = view.parts["body"]
        assert body.frame().size.width == size[0] - dashboard_window.SIDEBAR_W
        for child in body.subviews():
            frame = child.frame()
            assert frame.origin.x >= 0 and frame.origin.y >= 0
            assert frame.origin.x + frame.size.width <= body.bounds().size.width + 1, child
            assert frame.origin.y + frame.size.height <= body.bounds().size.height + 1, child


def test_first_run_names_the_key_and_goes_away_with_the_first_dictation():
    view = open_view(history=[], hotkey="fn")
    assert "Hold fn and say something" in texts(view.content)
    view.apply_update(fixture_dashboard(hotkey="fn"))
    assert "hero" not in view.parts
    assert "Meeting notes for the design review." in str(view.parts["text"].string())


def rows(count):
    return [{"text": "Dictation number {0}".format(i), "raw": "um dictation {0}".format(i),
             "created_at_ms": 1700000000000 - i * 60000} for i in range(count)]


def test_select_copy_and_raw_version():
    view = open_view(history=rows(3))
    board = view.pasteboard = FakePasteboard()
    keys = list(view.parts["row_views"])
    view.parts["row_views"][keys[1]].performClick_(None)
    click(view, "copy")
    assert board.written[0] == "Dictation number 1"
    assert str(view.parts["copy"].title()) == "Copied"
    view.parts["versions"][True].performClick_(None)
    assert str(view.parts["text"].string()) == "um dictation 1"
    # The other version has not been copied yet.
    assert str(view.parts["copy"].title()) == "Copy"
    click(view, "copy")
    assert board.written[0] == "um dictation 1"


def test_arrow_keys_walk_the_list_and_stop_at_the_ends():
    view = open_view(history=rows(3))
    keys = list(view.parts["row_views"])
    view.move(-1)
    assert view.selected == keys[0]
    view.move(1)
    view.move(1)
    view.move(1)
    assert view.selected == keys[2]


def test_new_dictation_is_followed_only_when_the_newest_was_open():
    view = open_view(history=rows(2))
    newer = [{"text": "Just now", "raw": "just now", "created_at_ms": 1700000090000}]
    view.apply_update(fixture_dashboard(history=newer + rows(2)))
    assert view.selected == "t1700000090000"
    view.select(list(view.parts["row_views"])[2])
    kept = view.selected
    newest = [{"text": "Later", "raw": "later", "created_at_ms": 1700000099000}]
    view.apply_update(fixture_dashboard(history=newest + newer + rows(2)))
    assert view.selected == kept
    # Deleted from under the reader: fall back to the newest.
    view.apply_update(fixture_dashboard(history=newest))
    assert view.selected == "t1700000099000"


def test_all_rows_and_the_end_of_a_long_dictation_can_be_reached():
    long = "We should agree on this first. " * 400 + "THE END"
    view = open_view(history=[{"text": long, "raw": long, "created_at_ms": 1700000001000}]
                     + rows(40))
    last = list(view.parts["row_views"].values())[-1].frame()
    document = view.parts["rows"].frame().size.height
    assert last.origin.y + last.size.height <= document
    text = view.parts["text"]
    text.layoutManager().ensureLayoutForTextContainer_(text.textContainer())
    used = text.layoutManager().usedRectForTextContainer_(text.textContainer())
    assert text.frame().size.height >= used.size.height
    assert text.enclosingScrollView().hasVerticalScroller()


def test_scroll_bars_never_cover_the_rows():
    from AppKit import NSScrollerStyleLegacy, NSScrollerStyleOverlay

    view = open_view(history=rows(40))
    for name in ("rows", "text"):
        scroll = view.parts[name].enclosingScrollView()
        scroll.setScrollerStyle_(NSScrollerStyleLegacy)
        assert scroll.scrollerStyle() == NSScrollerStyleOverlay


def test_search_filters_the_list_and_survives_an_update():
    view = open_view(history=rows(12))
    view.search("number 11")
    assert len(view.parts["row_views"]) == 1
    view.apply_update(fixture_dashboard(history=rows(12)))
    assert len(view.parts["row_views"]) == 1
    view.search("nothing like it")
    assert "Nothing matches that search." in texts(view.parts["rows"])


def test_failed_recording_offers_retry_and_delete():
    view = open_view(history=[], failed_audio=[failed_row()])
    assert "Not transcribed, 12 seconds" in str(
        list(view.parts["row_views"].values())[0].accessibilityLabel())
    click(view, "retry")
    click(view, "delete")
    assert [(item["action"], item["id"]) for item in view.sent] == [
        ("retry_failed_audio", "1800000000000"), ("delete_failed_audio", "1800000000000")]
    view.apply_reply({"type": "dashboard_action_reply", "ok": False, "scope": "failed_audio",
                      "message": "Still no connection."})
    assert view.page == "dictations" and "Still no connection." in texts(view.content)
    view.apply_update(fixture_dashboard(history=[], failed_audio=[failed_row(retrying=True)]))
    assert not view.parts["retry"].isEnabled() and not view.parts["delete"].isEnabled()
    assert str(view.parts["retry"].title()) == "Trying again"


def test_phase_lights_the_key_only_while_the_microphone_is_on():
    view = open_view()
    ui = {"dashboard": view}
    for phase, live in (("dictating", True), ("thinking", False), ("connecting", True),
                        ("idle", False), (None, False)):
        assert app_window.apply_dashboard_message(ui, {"type": "dashboard_phase", "phase": phase})
        assert bool(view.parts["keycap"].live) is live
        assert str(view.parts["hold"].stringValue()) == ("Listening" if live else "Hold to talk")


def test_fix_word_brings_the_selected_words_along():
    view = open_view(history=[{"text": "\U0001F600 ask Shunade today", "raw": "x",
                               "created_at_ms": 5}])
    view.parts["text"].setSelectedRange_((7, 7))
    click(view, "fix")
    assert view.page == "words"
    assert str(view.parts["heard"].stringValue()) == "Shunade"
    # With nothing selected the fields start empty.
    view = open_view()
    click(view, "fix")
    assert str(view.parts["heard"].stringValue()) == ""


def test_add_and_remove_words():
    view = open_view("words", taught=[{"kind": "alias", "heard": "jason", "write": "JSON"}])
    click(view, "add")
    assert view.sent == [] and "Type what Bolo should write." in texts(view.content)
    view.parts["heard"].setStringValue_("tell nix")
    view.parts["write"].setStringValue_("Telnyx")
    click(view, "add")
    assert view.sent.pop() == {"type": "dashboard_action", "action": "add_word",
                               "heard": "tell nix", "write": "Telnyx"}
    assert str(view.parts["write"].stringValue()) == ""
    view.parts["removes"][0].performClick_(None)
    assert view.sent.pop() == {"type": "dashboard_action", "action": "remove_word",
                               "kind": "alias", "heard": "jason", "write": "JSON"}


def test_every_listed_word_can_be_removed():
    signature = "Best regards,\n" + "Sam " * 80
    taught = [{"kind": "replacement", "heard": "my sign off", "write": signature},
              {"kind": "replacement", "heard": "um", "write": ""}]
    view = open_view("words", taught=taught)
    assert len(view.parts["removes"]) == 2
    for index, word in enumerate(taught):
        view.parts["removes"][index].performClick_(None)
        assert view.sent.pop() == dict(word, type="dashboard_action", action="remove_word")
    # A row that cannot be sent says so.
    view.remove_word({"taught": {"kind": "alias", "heard": "", "write": "x"}})
    assert view.sent == [] and "Bolo couldn\u2019t remove that. Try again." in texts(view.content)


def test_update_does_not_touch_a_half_typed_word():
    view = open_view("words")
    view.parts["write"].setStringValue_("Teln")
    view.apply_update(fixture_dashboard())
    assert str(view.parts["write"].stringValue()) == "Teln"


def test_suggestion_is_saved_or_dropped_in_the_learned_file(tmp_path):
    path, learning = words_payload(tmp_path, [("bow low", "Bolo", 1), ("pax", "Pages", 1)])
    view = open_view("words", learning=learning)
    click(view, "yes")
    saved = json.loads(path.read_text())["corrections"]
    assert saved["bow low"]["count"] == 2
    click(view, "no")
    assert list(json.loads(path.read_text())["corrections"]) == ["bow low"]
    assert "yes" not in texts(view.content) and view.sent == []
    view.parts["removes"][0].performClick_(None)
    assert json.loads(path.read_text())["corrections"] == {}


def test_suggestion_changed_elsewhere_is_reported_and_kept(tmp_path):
    path, learning = words_payload(tmp_path, [("bow low", "Bolo", 1)])
    view = open_view("words", learning=learning)
    path.write_text(json.dumps({"corrections": {
        "bow low": {"corrected": "Polo", "count": 1, "last_used": 1}}}))
    click(view, "yes")
    assert json.loads(path.read_text())["corrections"]["bow low"]["corrected"] == "Polo"
    assert "That correction just changed. Look at it again." in texts(view.content)


def test_style_text_is_saved_reset_and_validated(tmp_path):
    view = open_view("styles", prompts=prompts_payload(tmp_path))
    view.parts["styles"]["email"].performClick_(None)
    assert str(view.parts["prompt"].string()) == "Built in email"
    view.style_typed("Two short paragraphs.")
    view.show("settings")
    saved = json.loads((tmp_path / "prompts.json").read_text())
    assert saved["overrides"] == {"email": {"prompt": "Two short paragraphs."}}
    view.show("styles")
    assert str(view.parts["prompt"].string()) == "Two short paragraphs."
    click(view, "reset")
    assert json.loads((tmp_path / "prompts.json").read_text())["overrides"] == {}
    assert str(view.parts["prompt"].string()) == "Built in email"
    view.style_typed("   ")
    view.save_style()
    assert "The instructions can\u2019t be empty." in texts(view.content)
    assert view.drafts["email"] == "   "


def test_update_does_not_touch_half_typed_instructions(tmp_path):
    prompts = prompts_payload(tmp_path)
    view = open_view("styles", prompts=prompts)
    view.parts["prompt"].setString_("Half a sent")
    view.style_typed("Half a sent")
    view.apply_update(fixture_dashboard(prompts=prompts))
    assert str(view.parts["prompt"].string()) == "Half a sent"
    view.close()
    saved = json.loads((tmp_path / "prompts.json").read_text())
    assert saved["overrides"]["default"]["prompt"] == "Half a sent"


def test_style_apps_can_be_added_and_removed(tmp_path):
    prompts = prompts_payload(tmp_path, apps=[
        {"id": "com.apple.mail", "name": "Mail", "builtin": True},
        {"id": "com.example.fast", "name": "Fast"}])
    view = open_view("styles", prompts=prompts)
    view.show_style("email")
    # Apps Bolo knows by itself have no remove button.
    assert list(view.parts["unbind"]) == ["com.example.fast"]
    view.parts["unbind"]["com.example.fast"].performClick_(None)
    assert view.sent.pop() == {"type": "dashboard_action", "action": "unbind_app",
                               "bundle_id": "com.example.fast"}
    view.bind_app("/System/Library/CoreServices/Finder.app")
    sent = view.sent.pop()
    assert (sent["action"], sent["bundle_id"], sent["profile"]) == (
        "bind_app", "com.apple.finder", "email")
    view.bind_app(str(tmp_path))
    assert view.sent == [] and "Bolo can\u2019t use that app." in texts(view.content)


def test_an_old_pick_with_only_a_name_is_shown_and_can_be_removed(tmp_path):
    view = open_view("styles", prompts=prompts_payload(tmp_path, apps=[
        {"id": "", "name": "Old App"}, {"id": "", "name": ""}]))
    view.show_style("email")
    assert "Old App" in texts(view.content) and list(view.parts["unbind"]) == ["Old App"]
    view.parts["unbind"]["Old App"].performClick_(None)
    assert view.sent.pop() == {"type": "dashboard_action", "action": "unbind_app",
                               "name": "Old App"}


def test_instructions_stay_below_the_apps(tmp_path):
    def prompts(count):
        return prompts_payload(tmp_path, apps=[
            {"id": "com.example.a{0}".format(n), "name": "Some long app {0}".format(n)}
            for n in range(count)])

    def gap(view):
        apps, title = view.parts["apps"].frame(), view.parts["prompt_title"].frame()
        box = view.parts["prompt"].bolo_box.frame()
        assert box.origin.y == title.origin.y + 29
        footer = view.parts["style_footer"].frame()
        assert box.origin.y + box.size.height < footer.origin.y
        return title.origin.y - (apps.origin.y + apps.size.height)

    view = open_view("styles", prompts=prompts(1))
    view.show_style("email")
    top = view.parts["prompt_title"].frame().origin.y
    assert gap(view) == 28
    view.parts["prompt"].setString_("Half a sent")
    view.apply_update(fixture_dashboard(prompts=prompts(8)))
    assert gap(view) == 28 and view.parts["prompt_title"].frame().origin.y > top
    assert str(view.parts["prompt"].string()) == "Half a sent"
    # A wider window needs fewer rows.
    narrow = view.parts["prompt_title"].frame().origin.y
    view.window.setContentSize_((2000, 800))
    view.resized()
    assert gap(view) == 28 and view.parts["prompt_title"].frame().origin.y < narrow


def test_settings_save_one_field_at_a_time():
    view = open_view("settings")
    view.change("cleanup_mode", "grammar")
    view.change("language", "auto")
    assert view.sent == [
        {"type": "dashboard_action", "action": "save_settings", "cleanup_mode": "grammar"},
        {"type": "dashboard_action", "action": "save_settings", "language": "auto"}]
    assert view.data["cleanup_mode"] == "grammar"


def test_dictation_key_capture():
    view = open_view("settings")
    view.capture_key(97)
    assert view.sent == [], "nothing is taken before Change is pressed"
    click(view, "change")
    assert str(view.parts["cap"].title()) == "press a key"
    view.capture_key(0)
    assert view.capturing and view.sent == []
    view.capture_key(97)
    assert view.sent == [{"type": "dashboard_action", "action": "save_settings", "hotkey": "f6"}]
    assert not view.capturing and str(view.parts["cap"].title()) == "F6"
    click(view, "change")
    view.capture_key(53)
    assert not view.capturing and len(view.sent) == 1


def test_replacing_the_key_checks_it_then_restarts(monkeypatch):
    view = open_view("settings")
    assert "Connected" in texts(view.content)
    click(view, "key_replace")
    view.save_key()
    assert "Paste your Telnyx API key first." in texts(view.content)
    seen = []
    verdicts = [("invalid", "Telnyx didn\u2019t accept that key."), ("valid", "Key saved.")]

    class Now:
        def __init__(self, target, daemon):
            self.start = target

    monkeypatch.setattr("threading.Thread", Now)
    monkeypatch.setattr(view, "on_main", lambda call: call())
    monkeypatch.setattr(app_window, "validate_and_save_key",
                        lambda key: seen.append(key) or verdicts.pop(0))
    view.parts["key_field"].setStringValue_(" KEY1 ")
    view.save_key()
    assert view.sent == [] and str(view.parts["key_field"].stringValue()) == "KEY1"
    view.save_key()
    assert seen == ["KEY1", "KEY1"]
    assert view.sent == [{"type": "dashboard_action", "action": "restart"}]
    assert view.key_draft == "" and "key_field" not in view.parts


def test_an_update_never_wipes_a_key_being_pasted():
    view = open_view("settings", key_present=False)
    assert "key_field" in view.parts
    view = open_view("settings")
    click(view, "key_replace")
    view.parts["key_field"].setStringValue_("half")
    view.apply_update(fixture_dashboard())
    assert str(view.parts["key_field"].stringValue()) == "half"


def test_an_update_never_wipes_the_first_key():
    view = open_view("settings", key_present=False)
    field = view.parts["key_field"]
    view.window.makeFirstResponder_(field)
    field.currentEditor().insertText_replacementRange_("half", (0, 0))
    assert view.key_draft == "half"
    view.apply_update(fixture_dashboard(key_present=False))
    assert view.parts["key_field"] is field and str(field.stringValue()) == "half"
    # An answer to another setting still shows, and typing goes on.
    field.currentEditor().setSelectedRange_((2, 0))
    view.apply_reply({"type": "dashboard_action_reply", "scope": "settings", "ok": False,
                      "message": "Not saved.", "dashboard": fixture_dashboard(key_present=False)})
    field = view.parts["key_field"]
    assert "Not saved." in texts(view.content) and str(field.stringValue()) == "half"
    assert field.currentEditor().selectedRange().location == 2


def test_a_key_that_cannot_be_saved_says_so(monkeypatch):
    class Now:
        def __init__(self, target, daemon):
            self.start = target

    def full(*_):
        raise OSError(28, "No space left on device")

    view = open_view("settings", key_present=False)
    monkeypatch.setattr("threading.Thread", Now)
    monkeypatch.setattr(view, "on_main", lambda call: call())
    monkeypatch.setitem(app_window.PROVIDER_KEY_FETCHERS, "telnyx", lambda key: 200)
    monkeypatch.setattr(app_window.bolo_env, "write_env_value", full)
    view.parts["key_field"].setStringValue_("KEY1")
    view.save_key()
    assert str(view.parts["key_save"].title()) == "Save" and view.parts["key_save"].isEnabled()
    assert any("couldn\u2019t save it (No space left on device)" in line
               for line in texts(view.content))
    assert view.sent == [] and str(view.parts["key_field"].stringValue()) == "KEY1"


def test_settings_offer_the_missing_permission():
    broken = open_view("settings", accessibility_state="unavailable")
    assert str(broken.parts["allow"].title()) == "Fix Accessibility"
    assert not any(line.lower().endswith("allowed") for line in texts(broken.content))
    click(broken, "allow")
    assert broken.sent == [{"type": "dashboard_action", "action": "fix_accessibility"}]
    view = open_view("settings", accessibility_state="warn")
    click(view, "allow")
    assert view.sent == [{"type": "dashboard_action", "action": "fix_accessibility"}]
    assert "allow" not in open_view("settings").parts


def test_offline_model_states():
    models = [{"id": "english", "state": "missing"}, {"id": "multilingual", "state": "missing"}]
    view = open_view("settings", offline_models=models)
    assert str(view.parts["download"].title()) == "Download"
    models[0]["state"] = "downloading"
    view = open_view("settings", offline_models=models)
    assert "download" not in view.parts and "Downloading English" in texts(view.content)
    models[0]["state"] = "ready"
    view = open_view("settings", offline_models=models)
    assert "English" in texts(view.content)
    assert str(view.parts["download"].title()) == "Add another"


def test_speed_page_lists_timings_and_sends_its_requests():
    view = open_view("speed", diagnostics=[timing(2), timing(1, outcome="stt_failed")])
    shown = texts(view.content)
    assert "Not transcribed" in shown and "Usual time from letting go to typed: 750 ms" in shown
    for name in ("log", "health", "setup"):
        click(view, name)
    assert [item["action"] for item in view.sent] == ["open_log", "health_check", "open_setup"]
    assert "Nothing dictated since Bolo started." in texts(open_view("speed").content)


def test_replies_land_on_their_own_page():
    view = open_view("settings")
    reply = {"type": "dashboard_action_reply", "ok": True, "message": "Bolo 1.9.0 is the latest."}
    assert view.apply_reply(reply)
    assert "Bolo 1.9.0 is the latest." in texts(view.content)
    assert not view.apply_reply({"type": "other"})
    view.apply_reply({"type": "dashboard_action_reply", "ok": False, "scope": "words",
                      "message": "Could not save."})
    assert "Could not save." not in texts(view.content)


def test_activate_can_open_a_page():
    view = open_view()
    assert app_window.apply_dashboard_message(
        {"dashboard": view}, {"type": "dashboard_activate", "page": "words"}) is False
    assert view.page == "words"
    view.activate("nonsense")
    assert view.page == "words"


def test_closing_the_window_ends_the_session():
    view = open_view()
    app_window.reset_state()
    view.delegate.windowWillClose_(None)
    assert app_window.STATE["user_done"] is True
    assert app_window.STATE["finish_button"] is False
    app_window.reset_state()
