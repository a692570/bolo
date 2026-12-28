"""Tests for first-run setup.

Every window is built in preview mode: nothing is shown, nothing takes
focus, and no real key, marker or System Settings pane is touched.
"""

import pytest

import app_window
import setup_window

KEY, MIC, ACCESS, PRACTICE, READY = (
    app_window.SCREEN_CONNECT_SPEECH, app_window.SCREEN_MICROPHONE,
    app_window.SCREEN_ACCESSIBILITY, app_window.SCREEN_PRACTICE, app_window.SCREEN_READY)
STEPS = (KEY, MIC, ACCESS, PRACTICE, READY)


def payload(screen=None, **wizard):
    """The shape the runtime sends."""
    facts = {"key_missing": True, "accessibility_state": "warn", "microphones": 1,
             "hotkey": "right_option", "activate": False}
    facts.update(wizard)
    out = {"mode": "onboarding", "title": "Set up Bolo", "write_marker": True, "wizard": facts}
    if screen:
        out["screen"] = screen
    return out


@pytest.fixture
def open_setup():
    pytest.importorskip("AppKit")
    app_window.reset_state()

    def build(screen=None, **wizard):
        ui = app_window.build_ui(payload(screen, **wizard), preview=True)
        return ui

    yield build
    app_window.reset_state()


def texts(view):
    from AppKit import NSTextField

    out = [str(view.stringValue())] if isinstance(view, NSTextField) else []
    for child in view.subviews():
        out += texts(child)
    return out


def title(ui, name="primary"):
    view = ui["setup"].parts.get(name)
    return str(view.title()) if view is not None else None


def test_key_step_shows_only_when_the_key_is_missing():
    assert app_window.onboarding_screen_queue(payload()) == [KEY, MIC, ACCESS, PRACTICE, READY]
    assert app_window.onboarding_screen_queue(payload(key_missing=False)) == [
        MIC, ACCESS, PRACTICE, READY]


def test_window_opens_on_the_first_step_from_the_runtime_payload(open_setup):
    ui = open_setup(hotkey="fn", microphones=2)
    view = ui["setup"]
    assert view.screen == KEY and "Step 1 of 5" in texts(ui["content"])
    assert view.facts == {"key_missing": True, "trust": "warn", "microphones": 2, "hotkey": "fn"}
    assert not ui["window"].isVisible()
    # A step the queue does not have cannot be asked for.
    assert open_setup(KEY, key_missing=False)["setup"].screen == MIC


@pytest.mark.parametrize("dark", (False, True))
@pytest.mark.parametrize("screen", STEPS)
def test_every_step_fits(screen, dark):
    pytest.importorskip("AppKit")
    app_window.reset_state()
    ui = app_window.build_ui(payload(screen, hotkey="right_control"), preview=True, dark=dark)
    left = []
    for child in ui["content"].subviews():
        frame = child.frame()
        assert frame.origin.y >= 0
        assert frame.origin.y + frame.size.height <= setup_window.HEIGHT
        if frame.origin.x < setup_window.LEFT_W:
            assert frame.origin.x + frame.size.width <= setup_window.LEFT_W, child
            left.append((frame.origin.y, frame.origin.y + frame.size.height))
    # Text never runs into the buttons.
    left.sort()
    text = [span for span in left if span[0] < setup_window.HEIGHT - 80]
    assert all(a[1] <= b[0] + 1 for a, b in zip(text, text[1:]))
    assert text[-1][1] <= setup_window.HEIGHT - 72
    app_window.reset_state()


def test_every_unfinished_step_can_be_left(open_setup):
    for screen in STEPS:
        ui = open_setup(screen)
        app_window.reset_state()
        if screen == READY:
            assert title(ui, "later") is None
            continue
        assert title(ui, "later") == "Finish later"
        app_window.STATE["finish_button"] = True
        ui["setup"].parts["later"].performClick_(None)
        assert app_window.STATE["user_done"] is True
        assert app_window.STATE["finish_button"] is False


def test_key_is_checked_before_setup_moves_on(open_setup, monkeypatch):
    ui = open_setup(KEY)
    view = ui["setup"]
    view.parts["primary"].performClick_(None)
    assert "Paste your Telnyx API key first." in texts(ui["content"])
    verdicts = [("invalid", "Telnyx didn\u2019t accept that key."), ("valid", "Key saved.")]
    checked = []

    class Now:
        def __init__(self, target, daemon):
            self.start = target

    monkeypatch.setattr(setup_window.threading, "Thread", Now)
    monkeypatch.setattr(view, "on_main", lambda call: call())
    monkeypatch.setattr(app_window, "validate_and_save_key",
                        lambda key: checked.append(key) or verdicts.pop(0))
    view.parts["key"].setStringValue_(" KEY1 ")
    view.parts["primary"].performClick_(None)
    assert view.screen == KEY
    assert "Telnyx didn\u2019t accept that key." in texts(ui["content"])
    assert str(view.parts["key"].stringValue()) == "KEY1", "a rejected key stays to be fixed"
    view.parts["primary"].performClick_(None)
    assert checked == ["KEY1", "KEY1"]
    assert view.screen == MIC and view.key_draft == ""
    # The step count does not change under the person.
    assert "Step 2 of 5" in texts(ui["content"])


def test_a_key_that_cannot_be_saved_says_so(open_setup, monkeypatch):
    class Now:
        def __init__(self, target, daemon):
            self.start = target

    def refused(*_):
        raise PermissionError(13, "Permission denied")

    ui = open_setup(KEY)
    view = ui["setup"]
    before = title(ui)
    monkeypatch.setattr(setup_window.threading, "Thread", Now)
    monkeypatch.setattr(view, "on_main", lambda call: call())
    monkeypatch.setitem(app_window.PROVIDER_KEY_FETCHERS, "telnyx", lambda key: 200)
    monkeypatch.setattr(app_window.bolo_env, "write_env_value", refused)
    view.parts["key"].setStringValue_("KEY1")
    view.parts["primary"].performClick_(None)
    assert view.screen == KEY and not view.checking and title(ui) == before
    assert any("couldn\u2019t save it (Permission denied)" in line for line in texts(ui["content"]))
    assert str(view.parts["key"].stringValue()) == "KEY1"


def test_key_step_links_to_the_portal():
    assert app_window.WIZARD_PROVIDERS == ("telnyx",)
    assert app_window.WIZARD_PROVIDER_LINKS["telnyx"] == "https://portal.telnyx.com/"


def test_no_microphone_is_said_plainly():
    facts = app_window.runtime_facts(payload(microphones=0))
    assert "can\u2019t find a microphone" in setup_window.body(MIC, facts)
    facts = app_window.runtime_facts(payload(hotkey="f6"))
    assert "hold F6" in setup_window.body(MIC, facts)


def test_unknown_microphones_are_not_reported_as_missing():
    facts = app_window.runtime_facts(payload(microphones=None))
    assert "Click Allow" in setup_window.body(MIC, facts)


def test_only_the_runtime_moves_the_permission_step_on(open_setup, monkeypatch):
    monkeypatch.delenv("BOLO_BUNDLE_MODE", raising=False)
    ui = open_setup(ACCESS)
    view = ui["setup"]
    assert title(ui) == "Open System Settings"
    view.parts["primary"].performClick_(None)
    app_window.apply_runtime_trust_reply(ui, {"type": "trust_reply", "trusted": False})
    app_window.apply_runtime_trust_reply(ui, {"type": "trust_reply", "trusted": "yes"})
    app_window.apply_runtime_trust_reply(ui, {"type": "other", "trusted": True})
    assert view.screen == ACCESS and title(ui) == "Open System Settings"
    app_window.apply_runtime_trust_reply(ui, {"type": "trust_reply", "trusted": True})
    assert view.screen == PRACTICE


def test_permission_that_needs_a_restart_says_so(open_setup, monkeypatch):
    monkeypatch.setenv("BOLO_BUNDLE_MODE", "1")
    ui = open_setup(ACCESS)
    app_window.apply_runtime_trust_reply(
        ui, {"type": "trust_reply", "trusted": True, "restart_needed": True})
    assert ui["setup"].screen == ACCESS
    assert title(ui) == app_window.RESTART_TITLE
    assert "Bolo is allowed. Restart it to finish." in texts(ui["content"])


def test_trust_is_asked_for_only_on_the_permission_step(open_setup):
    ui = open_setup(MIC)
    assert ui["accessibility"]["active"] is False
    ui["setup"].advance()
    assert ui["accessibility"] == {"active": True, "next_check": 0.0}
    app_window.apply_runtime_trust_reply(ui, {"type": "trust_reply", "trusted": True})
    assert ui["accessibility"]["active"] is False


def test_practice_waits_for_a_dictation_that_was_really_typed(open_setup):
    ui = open_setup(PRACTICE)
    view = ui["setup"]
    assert title(ui) is None, "there is nothing to press until Bolo has typed"
    view.parts["practice"].setString_("typed by hand")
    app_window.apply_try_it_complete(ui, {"try_it_complete": True})
    app_window.apply_try_it_complete(ui, {"try_it_complete": True, "insert_trusted": False})
    assert title(ui) is None and app_window.STATE["practice_done"] is False
    app_window.apply_try_it_complete(ui, {"try_it_complete": True, "insert_trusted": True})
    assert title(ui) == "Continue" and app_window.STATE["practice_done"] is True
    assert str(view.parts["practice"].string()) == "typed by hand"


def test_practice_field_has_the_cursor_and_the_key_lights_up(open_setup):
    ui = open_setup(PRACTICE)
    view = ui["setup"]
    assert ui["window"].firstResponder() == view.parts["practice"]
    for phase, live in (("dictating", True), ("thinking", False)):
        app_window.apply_line(
            ui, ui["app"], '{"type": "dashboard_phase", "phase": "%s"}' % phase)
        assert bool(view.parts["keycap"].live) is live


def test_done_is_the_only_finish(open_setup):
    ui = open_setup(READY)
    assert title(ui) == "Done"
    ui["setup"].parts["primary"].performClick_(None)
    assert app_window.STATE["user_done"] is True and app_window.STATE["finish_button"] is True
    assert app_window.STATE["screen"] == READY
    # Closing the window with the red button is not a finish.
    app_window.reset_state()
    ui["delegate"].windowWillClose_(None)
    assert app_window.STATE["user_done"] is True and app_window.STATE["finish_button"] is False
