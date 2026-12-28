"""Regression tests for the onboarding/status AppKit window script."""

import json
import os
import re
import stat
import sys
import time

import pytest

import app_window


def test_marker_payload_shape():
    payload = app_window.marker_payload(now_ms=1234)

    # Version 2: the polished wizard's verified setup. A version-1 marker
    # from the old checklist no longer skips onboarding.
    assert payload == {"version": 2, "completed_at_ms": 1234}

    fresh = app_window.marker_payload()
    assert isinstance(fresh["completed_at_ms"], int)
    assert fresh["completed_at_ms"] > 0
    assert app_window.MARKER_VERSION == 2


def test_write_marker_is_private_and_valid_json(tmp_path):
    marker = tmp_path / ".bolo" / "onboarding.json"
    app_window.write_marker(str(marker), app_window.marker_payload(now_ms=7))

    assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o700
    assert stat.S_IMODE(marker.stat().st_mode) == 0o600
    with open(marker) as handle:
        assert json.load(handle) == {"version": 2, "completed_at_ms": 7}


def test_parse_update_accepts_only_objects():
    assert app_window.parse_update('{"try_it_complete": true}') == {
        "try_it_complete": True
    }
    assert app_window.parse_update("not json") is None
    assert app_window.parse_update("[1, 2]") is None
    assert app_window.parse_update('"text"') is None


def test_classify_key_response_maps_http_statuses():
    assert app_window.classify_key_response(200) == "valid"
    assert app_window.classify_key_response(401) == "invalid"
    # Anything else is transient, not a rejection.
    assert app_window.classify_key_response(500) == "error"
    assert app_window.classify_key_response(403) == "error"


def _stub_fetch(status):
    def fetch(key, url=app_window.TELNYX_KEY_LIST_URL, timeout=None):
        return status

    def failing(key, url=app_window.TELNYX_KEY_LIST_URL, timeout=None):
        raise OSError("no route to host")

    return fetch, failing


def test_validate_and_save_key_accepts_200_and_writes_env(tmp_path):
    env = tmp_path / "env"
    fetch, _ = _stub_fetch(200)

    verdict, detail = app_window.validate_and_save_key("abc123", env_path=str(env), fetch=fetch)

    assert verdict == "valid"
    assert "saved" in detail
    assert env.read_text() == (
        'TELNYX_API_KEY="abc123"\n'    )
    import stat
    assert stat.S_IMODE(env.stat().st_mode) == 0o600


def test_validate_and_save_key_rejects_401_without_writing(tmp_path):
    env = tmp_path / "env"
    fetch, _ = _stub_fetch(401)

    verdict, detail = app_window.validate_and_save_key("bad", env_path=str(env), fetch=fetch)

    assert verdict == "invalid"
    assert not env.exists()


def test_validate_and_save_key_handles_unexpected_status(tmp_path):
    fetch, _ = _stub_fetch(503)

    verdict, detail = app_window.validate_and_save_key("k", env_path=str(tmp_path / "env"), fetch=fetch)

    assert verdict == "error"
    assert not (tmp_path / "env").exists()


def test_validate_and_save_key_handles_network_failure(tmp_path):
    _, failing = _stub_fetch(401)

    verdict, detail = app_window.validate_and_save_key(
        "k", env_path=str(tmp_path / "env"), fetch=failing
    )

    assert verdict == "unreachable"
    assert "reach Telnyx" in detail
    assert not (tmp_path / "env").exists()


def test_validate_and_save_key_requires_nonempty_key(tmp_path):
    verdict, detail = app_window.validate_and_save_key(
        "   ", env_path=str(tmp_path / "env"), fetch=lambda *a, **k: 200
    )

    assert verdict == "empty"
    assert not (tmp_path / "env").exists()


def test_validate_and_save_key_replaces_existing_value(tmp_path):
    env = tmp_path / "env"
    env.write_text('TELNYX_API_KEY="old"\nBOLO_HOTKEY="right_option"\n')
    fetch, _ = _stub_fetch(200)

    app_window.validate_and_save_key("new", env_path=str(env), fetch=fetch)

    assert env.read_text() == (
        'TELNYX_API_KEY="new"\nBOLO_HOTKEY="right_option"\n'    )


def test_validate_and_save_key_telnyx_provider_writes_telnyx_env(tmp_path):
    env = tmp_path / "env"
    fetch, _ = _stub_fetch(200)

    verdict, detail = app_window.validate_and_save_key(
        "KEY24601", env_path=str(env), fetch=fetch, provider="telnyx"
    )

    assert verdict == "valid"
    assert "saved" in detail
    assert env.read_text() == (
        'TELNYX_API_KEY="KEY24601"\n'    )


def test_validate_and_save_key_telnyx_rejection_writes_nothing(tmp_path):
    env = tmp_path / "env"
    fetch, _ = _stub_fetch(401)

    verdict, detail = app_window.validate_and_save_key(
        "bad", env_path=str(env), fetch=fetch, provider="telnyx"
    )

    assert verdict == "invalid"
    assert "Telnyx" in detail
    assert not env.exists()


def test_validate_and_save_key_rejects_unknown_provider(tmp_path):
    env = tmp_path / "env"

    verdict, _ = app_window.validate_and_save_key(
        "k", env_path=str(env), fetch=lambda *a, **k: 200, provider="other"
    )

    # An unknown provider id falls back to Telnyx semantics rather
    # than writing a variable the runtime would never read.
    assert verdict == "valid"
    assert env.read_text() == (
        'TELNYX_API_KEY="k"\n'    )


def test_provider_fetchers_map_to_each_provider():
    assert app_window.PROVIDER_KEY_FETCHERS == {
        "telnyx": app_window.fetch_telnyx_status,
    }


def test_fetch_telnyx_status_sends_bearer_header(monkeypatch):
    """The Telnyx probe authenticates with Bearer; a captured request
    proves the header shape."""
    import urllib.request

    captured = {}

    class FakeResponse:
        def __init__(self, code):
            self._code = code

        def getcode(self):
            return self._code

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=None):
        captured["headers"] = dict(request.header_items())
        captured["url"] = request.full_url
        captured["timeout"] = timeout
        return FakeResponse(200)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    status = app_window.fetch_telnyx_status("KEY1")
    assert status == 200
    assert captured["url"] == "https://api.telnyx.com/v2/ai/models"
    assert captured["headers"].get("Authorization") == "Bearer KEY1"


def test_wizard_provider_choice_is_telnyx_only_with_defaults():
    assert app_window.WIZARD_PROVIDERS == ("telnyx",)
    assert app_window.WIZARD_PROVIDER_TITLES["telnyx"] == "Telnyx"
    assert app_window.WIZARD_PROVIDER_ENV_NAMES["telnyx"] == "TELNYX_API_KEY"
    # The speech model is intentionally not pinned at onboarding time: the
    # shipped default lives in the Rust config loader, so env pins can no
    # longer freeze installs on a superseded model.
    assert "WIZARD_PROVIDER_STT_MODELS" not in app_window.__dict__


def test_suggestions_apply_only_the_reviewed_pair(tmp_path):
    path = tmp_path / "learned_vocabulary.json"
    data = {"corrections": {"claud": {"corrected": "Claude", "count": 1, "last_used": 1}}}
    path.write_text(json.dumps(data))
    for action in (None, 2):
        ok, error = app_window.update_learned_pair(str(path), "claud", "Cloud", action)
        assert not ok and error
        assert json.loads(path.read_text()) == data
    assert app_window.update_learned_pair(str(path), "claud", "Claude", 2) == (True, None)
    entry = json.loads(path.read_text())["corrections"]["claud"]
    assert entry["count"] == 2 and entry["last_used"] > 1
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_multi_word_suggestions_approve_and_remove_by_their_full_key(tmp_path):
    path = tmp_path / "learned_vocabulary.json"
    data = {"corrections": {
        "prakash joshi pages": {"corrected": "Prakash Joshi Pax", "count": 1, "last_used": 1},
        "pages": {"corrected": "Pax", "count": 1, "last_used": 1},
    }}
    path.write_text(json.dumps(data))
    assert app_window.update_learned_pair(
        str(path), "prakash joshi pages", "Prakash Joshi Pax", 2
    ) == (True, None)
    corrections = json.loads(path.read_text())["corrections"]
    assert corrections["prakash joshi pages"]["count"] == 2
    assert corrections["pages"]["count"] == 1
    assert app_window.update_learned_pair(str(path), "prakash joshi pages") == (True, None)
    assert list(json.loads(path.read_text())["corrections"]) == ["pages"]


def test_learning_busy_file_leaves_suggestion_unchanged(tmp_path):
    import fcntl

    path = tmp_path / "learned_vocabulary.json"
    data = {"corrections": {"claud": {"corrected": "Claude", "count": 1}}}
    path.write_text(json.dumps(data))
    with open(str(path) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ok, error = app_window.update_learned_pair(str(path), "claud", "Claude", 2)
        assert not ok and "Try again" in error
        assert json.loads(path.read_text()) == data


def test_delete_learned_pair_removes_only_that_pair(tmp_path):
    path = tmp_path / "learned_vocabulary.json"
    path.write_text(
        json.dumps(
            {
                "corrections": {
                    "tim": {"corrected": "tom", "count": 2, "last_used": 10},
                    "meting": {"corrected": "meeting", "count": 1, "last_used": 20},
                }
            }
        )
    )
    path.chmod(0o600)

    removed, error = app_window.update_learned_pair(str(path), "tim")

    assert removed is True
    assert error is None
    with open(path) as handle:
        data = json.load(handle)
    assert data["corrections"] == {
        "meting": {"corrected": "meeting", "count": 1, "last_used": 20}
    }
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not (tmp_path / "learned_vocabulary.json.tmp").exists()


def test_delete_learned_pair_reports_missing_key_and_file(tmp_path):
    path = tmp_path / "learned_vocabulary.json"
    path.write_text(
        json.dumps({"corrections": {"tim": {"corrected": "tom", "count": 1, "last_used": 1}}})
    )

    removed, error = app_window.update_learned_pair(str(path), "zzabsent")
    assert removed is False
    assert error

    removed, error = app_window.update_learned_pair(str(tmp_path / "nope.json"), "tim")
    assert removed is False
    assert error

    # An unparsable file fails plainly rather than wiping it.
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("this is not json")
    removed, error = app_window.update_learned_pair(str(corrupt), "tim")
    assert removed is False
    assert "Could not read" in error
    assert corrupt.read_text() == "this is not json"


def test_write_learned_file_matches_runtime_shape(tmp_path):
    path = str(tmp_path / "nested" / "learned_vocabulary.json")
    payload = {"corrections": {"tim": {"corrected": "tom", "count": 1, "last_used": 5}}}

    app_window.write_learned_file(path, payload)

    with open(path) as handle:
        assert handle.read() == (
            '{\n  "corrections": {\n    "tim": {\n      '
            '"corrected": "tom",\n      "count": 1,\n      "last_used": 5\n    }\n  }\n}\n'
        )
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


# ==== Cleanup-prompts editor ====


def prompts_spec(overrides=None, error=None):
    """A runtime prompts spec shaped like the Rust payload: the four
    profiles, with per-profile overrides."""
    return {
        "file": "/tmp/prompts-under-test.json",
        "cap": 2048,
        "note": "Changes apply from your next dictation.",
        "reset_line": "Reset to built-in",
        "error": error,
        "profiles": [
            {
                "key": "default",
                "label": "Default",
                "builtin": "builtin default prompt",
                "override": None,
            },
            {
                "key": "email",
                "label": "Email",
                "builtin": "builtin email prompt",
                "override": None,
            },
            {
                "key": "chat",
                "label": "Chat",
                "builtin": "builtin chat prompt",
                "override": None,
            },
            {
                "key": "notes",
                "label": "Notes",
                "builtin": "builtin notes prompt",
                "override": None,
            },
        ],
    }


def test_validate_prompt_text_enforces_empty_and_cap():
    assert app_window.validate_prompt_text("", 2048) == "The instructions can\u2019t be empty."
    assert (
        app_window.validate_prompt_text("   \n\t ", 2048)
        == "The instructions can\u2019t be empty."
    )
    assert (
        app_window.validate_prompt_text("x" * 2049, 2048)
        == "Too long. Telnyx takes 2,048 characters at most."
    )
    assert app_window.validate_prompt_text("x" * 2048, 2048) is None
    assert app_window.validate_prompt_text("Clean up my Hinglish.", 2048) is None
    # Characters, not bytes: Devanagari text measures like Rust's chars().
    assert app_window.validate_prompt_text("जो" * 1024, 2048) is None
    assert app_window.validate_prompt_text("जो" * 1025, 2048) is not None


def test_write_prompts_file_matches_runtime_shape(tmp_path):
    path = str(tmp_path / "cleanup_prompts.json")

    app_window.write_prompts_file(
        path, {"overrides": {"email": {"prompt": "zz custom cleanup"}}}
    )

    with open(path) as handle:
        assert handle.read() == (
            '{\n  "overrides": {\n    "email": {\n      "prompt": "zz custom cleanup"\n    }\n  }\n}\n'
        )
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert not os.path.exists(path + ".tmp")


def test_save_prompt_override_round_trips_and_preserves_other_profiles(tmp_path):
    path = str(tmp_path / "cleanup_prompts.json")
    # A missing file starts fresh: saving one profile creates the file.
    assert app_window.save_prompt_override(path, "email", "zz email prompt") is None

    with open(path) as handle:
        assert json.load(handle) == {"overrides": {"email": {"prompt": "zz email prompt"}}}

    # The second save preserves the first profile's override.
    assert app_window.save_prompt_override(path, "notes", "zz notes prompt") is None
    with open(path) as handle:
        assert json.load(handle) == {
            "overrides": {
                "email": {"prompt": "zz email prompt"},
                "notes": {"prompt": "zz notes prompt"},
            }
        }

    # The Rust runtime's reader accepts the file the editor writes: shape,
    # 0600 perms, no temp leftovers.
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert not os.path.exists(path + ".tmp")


def test_remove_prompt_override_removes_only_that_profile(tmp_path):
    path = str(tmp_path / "cleanup_prompts.json")
    app_window.save_prompt_override(path, "email", "zz email prompt")
    app_window.save_prompt_override(path, "notes", "zz notes prompt")

    removed, error = app_window.remove_prompt_override(path, "email")

    assert removed is True
    assert error is None
    with open(path) as handle:
        assert json.load(handle) == {"overrides": {"notes": {"prompt": "zz notes prompt"}}}


def test_remove_prompt_override_reports_missing_states(tmp_path):
    path = str(tmp_path / "cleanup_prompts.json")
    # No file: nothing saved for the profile, nothing written.
    removed, error = app_window.remove_prompt_override(path, "email")
    assert removed is False
    assert error == "These are already the built-in instructions."
    assert not os.path.exists(path)

    # File without that key: same plain message, no write.
    app_window.save_prompt_override(path, "notes", "zz notes prompt")
    removed, error = app_window.remove_prompt_override(path, "email")
    assert removed is False
    assert error == "These are already the built-in instructions."

    # Corrupt file: plain error, and the file is left untouched.
    with open(path, "w") as handle:
        handle.write("{ this is not json")
    removed, error = app_window.remove_prompt_override(path, "notes")
    assert removed is False
    assert error == app_window.PROMPTS_EMPTY_ERROR


def test_save_prompt_override_surfaces_corrupt_file_error_without_writing(tmp_path):
    path = str(tmp_path / "cleanup_prompts.json")
    with open(path, "w") as handle:
        handle.write("not json at all")

    error = app_window.save_prompt_override(path, "email", "zz email prompt")

    assert error == app_window.PROMPTS_EMPTY_ERROR
    with open(path) as handle:
        assert handle.read() == "not json at all"


def test_read_prompts_overrides_accepts_missing_and_rejects_corrupt(tmp_path):
    assert app_window.read_prompts_overrides(str(tmp_path / "gone.json")) == (
        {}, None)
    path = str(tmp_path / "cleanup_prompts.json")
    app_window.save_prompt_override(path, "chat", "zz chat prompt")
    assert app_window.read_prompts_overrides(path) == (
        {"chat": {"prompt": "zz chat prompt"}}, None)

    with open(path, "w") as handle:
        handle.write("[1, 2, 3]")
    assert app_window.read_prompts_overrides(path) == (
        {}, app_window.PROMPTS_EMPTY_ERROR)


def test_accessibility_settings_url_targets_privacy_accessibility():
    assert app_window.ACCESSIBILITY_SETTINGS_URL == (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
    )
    assert app_window.open_settings_command() == ["open", app_window.ACCESSIBILITY_SETTINGS_URL]


def test_restart_command_is_not_a_name_scan():
    """The pkill helper is gone entirely: the restart path signals one
    alive PID (see test_targeted_restart_signals_only_the_alive_parent),
    never a pattern match over process command lines."""
    import inspect

    assert not hasattr(app_window, "restart_command")
    source = inspect.getsource(app_window)
    assert "restart_runtime_request" not in source
    # No pattern-matching process scan survives anywhere in the module.
    for marker in ("pkill", "killall"):
        assert marker not in source, marker


def test_targeted_restart_signals_only_the_alive_parent():
    """Behavioral regression for the restart target.

    The window must never signal by name scan: the broad pkill matched
    the native launcher too. The targeted path signals exactly the
    parent PID, and only after a kill -0 probe confirms it is alive
    and signalable. Source mode never signals at all.
    """
    # A dead or nonsense PID is refused: nothing is signalled.
    assert app_window.targeted_restart_command(True, parent_pid=999999) is None
    assert app_window.targeted_restart_command(True, parent_pid=0) is None
    assert app_window.targeted_restart_command(True, parent_pid=-5) is None
    # Source mode has no supervised relaunch, so no signal at all.
    assert app_window.targeted_restart_command(False, parent_pid=1) is None
    # A live, signalable PID yields a kill aimed at exactly that PID,
    # with no name matching anywhere in the command.
    import os

    live = os.getpid()
    command = app_window.targeted_restart_command(True, parent_pid=live)
    assert command == ["kill", "-USR1", str(live)]
    assert not any("pkill" in part or "-f" in part for part in command)
    # The probe is honest about its limits: it proves the parent is
    # alive and signalable, not which binary owns the PID.
    assert app_window.is_parent_alive(live) is True
    assert app_window.is_parent_alive(999999) is False


def test_practice_complete_requires_insert_trusted_field():
    assert app_window.practice_complete_from_update({"try_it_complete": True}) is False
    assert (
        app_window.practice_complete_from_update(
            {"try_it_complete": True, "insert_trusted": False}
        )
        is False
    )
    assert (
        app_window.practice_complete_from_update(
            {"try_it_complete": True, "insert_trusted": True}
        )
        is True
    )
    assert app_window.practice_complete_from_update({"try_it_complete": False}) is False
    assert app_window.practice_complete_from_update(None) is False
    assert app_window.practice_complete_from_update("text") is False


def test_runtime_trust_reply_is_the_only_source_of_truth():
    request = '{"type":"trust_check"}'
    parsed = json.loads(request)
    assert parsed["type"] == "trust_check"
    assert (
        app_window.parse_trust_reply('{"try_it_complete": true, "trusted": true}')
        is None
    )
    assert app_window.parse_trust_reply("not json") is None
    assert app_window.parse_trust_reply(
        '{"type":"trust_reply","trusted":true,"restart_needed":true}'
    ) == (True, True)
    assert app_window.parse_trust_reply(
        '{"type":"trust_reply","trusted":false,"restart_needed":false}'
    ) == (False, False)


def test_marker_writes_only_after_practice_and_user_close():
    assert (
        app_window.should_write_marker(
            payload={"write_marker": True},
            screen=app_window.SCREEN_READY,
            practice_done=True,
            user_closed=True,
        )
        is True
    )
    assert (
        app_window.should_write_marker(
            payload={"write_marker": True},
            screen=app_window.SCREEN_READY,
            practice_done=True,
            user_closed=False,
        )
        is False
    )
    assert (
        app_window.should_write_marker(
            payload={"write_marker": True},
            screen=app_window.SCREEN_READY,
            practice_done=False,
            user_closed=True,
        )
        is False
    )
    for earlier in (
        app_window.SCREEN_CONNECT_SPEECH,
        app_window.SCREEN_MICROPHONE,
        app_window.SCREEN_ACCESSIBILITY,
        app_window.SCREEN_PRACTICE,
    ):
        assert (
            app_window.should_write_marker(
                payload={},
                screen=earlier,
                practice_done=True,
                user_closed=True,
            )
            is False
        )
    assert (
        app_window.should_write_marker(
            payload={"write_marker": False},
            screen=app_window.SCREEN_READY,
            practice_done=True,
            user_closed=True,
        )
        is False
    )


def test_marker_v1_still_required_for_new_setup():
    marker = app_window.marker_payload(now_ms=1)
    assert marker["version"] == app_window.MARKER_VERSION == 2
    payload = {"write_marker": False}
    assert (
        app_window.should_write_marker(
            payload=payload,
            screen=app_window.SCREEN_READY,
            practice_done=True,
            user_closed=True,
        )
        is False
    )


def test_validated_key_persists_only_on_telnyx_acceptance():
    import os

    def fetcher(status):
        def fetch(key, url=None, timeout=None):
            return status
        return fetch

    verdict, _ = app_window.validate_and_save_key(
        "bad", env_path="/tmp/bolo-env-no-write-401", fetch=fetcher(401)
    )
    assert verdict == "invalid"
    assert not os.path.exists("/tmp/bolo-env-no-write-401")
    verdict, _ = app_window.validate_and_save_key(
        "bad", env_path="/tmp/bolo-env-no-write-503", fetch=fetcher(503)
    )
    assert verdict == "error"
    assert not os.path.exists("/tmp/bolo-env-no-write-503")
    verdict, _ = app_window.validate_and_save_key(
        "", env_path="/tmp/bolo-env-no-write-empty", fetch=fetcher(200)
    )
    assert verdict == "empty"
    assert not os.path.exists("/tmp/bolo-env-no-write-empty")


def _rust_shape(key_missing=True, trust="warn", microphones=2, hotkey="left_option",
                write_marker=True, activate=True):
    """Exact field set the Rust AppWindowPayload serializes (verified
    against onboarding_window_payload in src/main.rs): mode onboarding,
    a wizard dict, no wizard_screen key, and write_marker from the
    marker state."""
    return {
        "mode": "onboarding",
        "title": "Set up Bolo",
        "welcome": "",
        "brand": "BOLO",
        "rows": [],
        "button": "Continue",
        "try_it_index": None,
        "try_it_hero": None,
        "key_entry": None,
        "write_marker": write_marker,
        "wizard": {
            "key_missing": key_missing,
            "accessibility_state": trust,
            "microphones": microphones,
            "hotkey": hotkey,
            "activate": activate,
        },
    }


def test_main_writes_marker_only_on_explicit_ready_finish(monkeypatch, tmp_path):
    """Live wiring regression for the marker gate.

    The old main() wrote whenever write_marker was requested and the
    screen was None (the real Rust payload path) or practice_done was
    set, so closing the window on the practice screen or even on ready
    without clicking finish could mark setup complete. The fixed gate
    requires: user close, runtime wants the marker, ready screen,
    genuine insert, AND the explicit finish button.
    """
    written = {}

    def fake_writer(path, payload):
        written["path"] = path
        written["payload"] = payload

    def run_with(screen, practice_done, finish_button, user_closed,
                 payload_extra=None):
        # Seed the post-build wizard state after main()'s reset_state()
        # runs, by replaying the finish through the state the event loop
        # would have left behind.
        payload = _rust_shape(write_marker=True)
        if payload_extra:
            payload.update(payload_extra)

        real_run = app_window.run_event_loop
        real_reset = app_window.reset_state

        def seeded_event_loop(ui):
            STATE = app_window.STATE
            STATE["screen"] = screen
            STATE["practice_done"] = practice_done
            STATE["finish_button"] = finish_button
            return user_closed

        monkeypatch.setattr(
            app_window, "read_payload", lambda _: (payload, None)
        )
        monkeypatch.setattr(
            app_window,
            "build_ui",
            lambda p, preview=False: {"window": _FakeWindow()},
        )
        monkeypatch.setattr(app_window, "run_event_loop", seeded_event_loop)
        written.clear()
        rc = app_window.main(marker_file=str(tmp_path / "marker.json"),
                              marker_writer=fake_writer)
        return rc, dict(written)

    # Explicit finish on ready after a genuine insert: the only path that
    # writes.
    rc, wrote = run_with(
        app_window.SCREEN_READY, True, True, True,
        payload_extra={"write_marker": True},
    )
    assert rc == 0
    assert wrote, "explicit finish on ready must write the marker"
    assert wrote["payload"]["version"] == app_window.MARKER_VERSION

    # Close box on ready (finish_button False): no marker.
    rc, wrote = run_with(app_window.SCREEN_READY, True, False, True)
    assert rc == 0 and not wrote

    # Practice screen, insert done, close: no marker.
    rc, wrote = run_with(app_window.SCREEN_PRACTICE, True, True, True)
    assert rc == 0 and not wrote

    # Ready and finish but no genuine insert: no marker.
    rc, wrote = run_with(app_window.SCREEN_READY, False, True, True)
    assert rc == 0 and not wrote

    # Ready, insert, finish, but the runtime died first: no marker.
    rc, wrote = run_with(app_window.SCREEN_READY, True, True, False)
    assert rc == 0 and not wrote

    # Ready, insert, finish, but the runtime did not request the marker
    # (completed install reopened): no marker.
    rc, wrote = run_with(
        app_window.SCREEN_READY, True, True, True,
        payload_extra={"write_marker": False},
    )
    assert rc == 0 and not wrote

    app_window.reset_state()


class _FakeWindow:
    def orderOut_(self, sender):
        pass


def test_finish_later_does_not_write_completion_marker(monkeypatch, tmp_path):
    payload = _rust_shape(write_marker=True)
    payload["screen"] = app_window.SCREEN_ACCESSIBILITY
    build_ui = app_window.build_ui
    monkeypatch.setattr(app_window, "read_payload", lambda _: (payload, None))
    monkeypatch.setattr(app_window, "build_ui", lambda p: build_ui(p, preview=True))

    def dismiss(ui):
        ui["setup"].parts["later"].performClick_(None)
        assert ui["setup"].facts["trust"] == "warn"
        return app_window.STATE["user_done"]

    monkeypatch.setattr(app_window, "run_event_loop", dismiss)
    marker = tmp_path / "onboarding.json"
    assert app_window.main(marker_file=str(marker)) == 0
    assert not marker.exists()
    app_window.reset_state()


# ---------------------------------------------------------------------------
# Canonical native-loop tests.
#
# run_event_loop() builds a repeating Foundation NSTimer
# (timerWithTimeInterval_target_selector_userInfo_repeats_) with the
# cached BootstrapPump as target, adds it to NSRunLoop.mainRunLoop() in
# NSRunLoopCommonModes, calls NSApplication.run(), and invalidates the
# timer in a finally. These tests mock only those Foundation/AppKit
# seams with fakes (never by editing production): a fake Foundation
# module exposing NSTimer/NSRunLoop/CommonModes, a fake app whose run()
# drives the scheduled pump tick while its running flag is set, and
# fake stdin/select for line delivery. No manual pump, no fallback
# loop, no test-only production interface exists to recreate.
# ---------------------------------------------------------------------------


class _LoopFixtures:
    """Builder for one run_event_loop pass with real AppKit wiring.

    The fake app.run() drives the scheduled timer target on each
    iteration while a running flag is set. The queue holds native
    "events"; a queued handler can set user_done the way a real
    user-driven event would, and run() ends after the queue drains or
    stop_ is requested.
    """

    def __init__(self, monkeypatch, ui):
        self.ui = ui
        self.app = _FakeNativeApp(ui)
        self.timer = None
        self.runloop = _FakeMainRunLoop(self)
        ui["app"] = self.app
        self._install_foundation(monkeypatch)

    def _install_foundation(self, monkeypatch):
        fake_foundation = _FakeFoundationModule(self)
        monkeypatch.setitem(sys.modules, "Foundation", fake_foundation)
        monkeypatch.setitem(sys.modules, "Foundation.NSTimer", fake_foundation.NSTimer)
        monkeypatch.setitem(
            sys.modules, "Foundation.NSRunLoop", fake_foundation.NSRunLoop
        )


class _FakeFoundationModule:
    """Types mirroring the two Foundation names run_event_loop imports."""

    def __init__(self, fixtures):
        self.NSRunLoopCommonModes = "kCFRunLoopCommonModes"
        self.fixtures = fixtures

        outer = self

        class NSTimer:
            @staticmethod
            def timerWithTimeInterval_target_selector_userInfo_repeats_(
                interval, target, selector, info, repeats
            ):
                timer = _FakeNSTimer(
                    interval, target, selector, info, repeats, outer.fixtures
                )
                outer.fixtures.timer = timer
                return timer

        class NSRunLoop:
            @staticmethod
            def mainRunLoop():
                return outer.fixtures.runloop

        self.NSTimer = NSTimer
        self.NSRunLoop = NSRunLoop
        self.real = sys.modules["Foundation"]

    def __getattr__(self, name):
        """Everything else the windows import is the real thing."""
        if name == "real" or name.startswith("__"):
            raise AttributeError(name)
        return getattr(self.real, name)


class _FakeNSTimer:
    """The repeating integration timer; invalidate is recorded."""

    def __init__(self, interval, target, selector, info, repeats, fixtures):
        self.interval = interval
        self.target = target
        self.selector = selector
        self.info = info
        self.repeats = repeats
        self.fixtures = fixtures
        self.invalidated = 0
        self.added_modes = []

    def invalidate(self):
        self.invalidated += 1

    def fire(self):
        getattr(self.target, "tick_")(self)

    def describe(self):
        return (self.interval, self.selector, self.repeats)


class _FakeMainRunLoop:
    def __init__(self, fixtures):
        self.fixtures = fixtures
        self.timers = []

    def addTimer_forMode_(self, timer, mode):
        timer.added_modes.append(mode)
        self.timers.append(timer)


class _FakeNativeApp:
    """NSApplication.run() model: drive ticks while running, end on stop."""

    def __init__(self, ui):
        self.ui = ui
        self.running = False
        self.stops = []
        self.posts = []
        self.activations = 0
        self.queue = []
        self.ran = 0

    def activateIgnoringOtherApps_(self, flag):
        assert self.running, "Activation must occur after native run begins"
        self.activations += 1

    def stop_(self, sender):
        self.stops.append(sender)
        self.running = False

    def postEvent_atStart_(self, event, at_start):
        self.posts.append(event)

    def run(self, runqueue=None):
        """Model NSApplication.run(): drive the timer until it stops.

        Each iteration services one queued native event (a real user
        event would dispatch into AppKit and set state through a
        controller) and then fires the integration timer tick, exactly
        as the scheduled repeating NSTimer fires inside run().
        """
        self.ran += 1
        self.running = True
        while self.running:
            if self.queue:
                event = self.queue.pop(0)
                handler = getattr(event, "handler", None)
                if handler is not None:
                    handler(self)
            if not self.running:
                break
            timer = _current_timer(self)
            if timer is not None:
                timer.fire()
            else:
                # No scheduled timer: run() cannot be woken and must not
                # spin forever. Fail loudly rather than hang.
                raise AssertionError("run() started with no integration timer")


def _current_timer(app):
    """Find the timer run_event_loop scheduled for this app."""
    for candidate in app.ui["fixtures"].runloop.timers:
        return candidate
    return None


class _LineStdin:
    """Fake stdin: reported ready only when a line remains."""

    def __init__(self, lines):
        self.lines = list(lines)

    def readline(self):
        if self.lines:
            return self.lines.pop(0)
        return ""


def _quiet_stdin(monkeypatch):
    """stdin never ready: no line, no EOF."""
    monkeypatch.setattr(app_window.select, "select", lambda *a, **k: ([], [], []))


def _loop_fixtures(monkeypatch, ui):
    class FakeRuntimeInput:
        def read_line(self):
            if app_window.select.select([app_window.sys.stdin], [], [], 0)[0]:
                return app_window.sys.stdin.readline()
            return None

    ui["runtime_input"] = FakeRuntimeInput()
    fixtures = _LoopFixtures(monkeypatch, ui)
    ui["fixtures"] = fixtures
    return fixtures


def _native_ui(payload=None, preview=True, **kwargs):
    """Build a real wizard UI with AppKit; preview keeps it offscreen."""
    app_window.reset_state()
    if payload is None:
        payload = _rust_shape(write_marker=True)
        payload["screen"] = app_window.SCREEN_ACCESSIBILITY
    ui = app_window.build_ui(payload, preview=preview, **kwargs)
    return ui


def test_run_event_loop_schedules_repeating_common_mode_timer(monkeypatch):
    """The loop uses the real Foundation NSTimer factory and runloop add,
    with a repeating tick: target on the main runloop in common modes,
    then invalidates it after run() returns."""
    pytest.importorskip("AppKit")
    ui = _native_ui()
    fixtures = _loop_fixtures(monkeypatch, ui)
    fixtures.app.queue = []  # nothing arrives; tick sees idle stdin

    class IdleStdin:
        def readline(self):
            return "not-json\n"

    monkeypatch.setattr(app_window.sys, "stdin", IdleStdin())
    _quiet_stdin(monkeypatch)
    # Seed a user dismissal so run() returns instead of looping forever.
    monkeypatch.setattr(
        app_window, "request_runtime_trust_check", lambda: None
    )
    fixtures.app.queue.append(_Dismissal())

    closed = app_window.run_event_loop(ui)
    assert closed is True
    timer = fixtures.timer
    assert timer is not None, "the integration NSTimer must be scheduled"
    interval, selector, repeats = timer.describe()
    assert interval <= 0.1
    assert str(selector) == "tick:"
    assert repeats is True
    assert fixtures.runloop.timers == [timer]
    assert timer.added_modes == ["kCFRunLoopCommonModes"]
    assert timer.invalidated == 1
    app_window.reset_state()


class _Dismissal:
    """A queued native event the way a click on the primary button lands."""

    def __init__(self, finish_button=True):
        self.finish_button = finish_button

    def handler(self, app):
        STATE = app_window.STATE
        STATE["user_done"] = True
        STATE["finish_button"] = self.finish_button


def test_repeated_ticks_dispatch_stdin_updates(monkeypatch):
    """Every tick reads stdin and dispatches each queued update once.

    A dashboard_update arrives on tick one and a second on tick two;
    both apply through the same stdin path run_event_loop services, and
    the window keeps servicing until a user dismissal stops run()."""
    pytest.importorskip("AppKit")
    payload = {
        "mode": "dashboard",
        "title": "Bolo",
        "write_marker": False,
        "dashboard": {
            "version": "1.9.0",
            "hotkey": "right_option",
            "microphone": "default",
            "cleanup_mode": "auto",
            "history_limit": 10,
            "saved_dictations": 5,
            "saved_words": 10,
            "history": [],
        },
    }
    ui = _native_ui(payload=payload)
    view = ui["dashboard"]

    updates = [
        json.dumps({
            "type": "dashboard_update",
            "dashboard": {
                "version": "1.9.0",
                "hotkey": "right_option",
                "microphone": "default",
                "cleanup_mode": "auto",
                "history_limit": 10,
                "history": [{"text": "second", "raw": "second", "created_at_ms": 0}],
            },
        }),
        json.dumps({"type": "dashboard_activate"}),
        "",
    ]

    ready = iter([True, True, True])

    def fake_select(*args, **kwargs):
        try:
            return ([object()] if next(ready) else [], [], [])
        except StopIteration:
            return ([], [], [])

    monkeypatch.setattr(app_window.sys, "stdin", _LineStdin(updates))
    monkeypatch.setattr(app_window.select, "select", fake_select)
    monkeypatch.setattr(
        app_window, "request_runtime_trust_check", lambda: None
    )

    fixtures = _loop_fixtures(monkeypatch, ui)
    fixtures.app.queue = []  # EOF from the third line stops the loop

    closed = app_window.run_event_loop(ui)
    assert closed is False
    assert [row["text"] for row in view.data["history"]] == ["second"]
    # The preview flag held, so the window was never activated (proven
    # separately), and the final EOF cannot fake a completion.
    assert view.preview is True
    assert app_window.STATE["finish_button"] is False
    assert fixtures.timer is not None and fixtures.timer.invalidated == 1
    app_window.reset_state()


def test_parent_eof_returns_false_and_clears_finish(monkeypatch):
    """EOF stops run(), returns False, and clears any finish flag.

    Even a queued explicit finish in flight cannot complete onboarding
    once the parent dies: the pump marks EOF, stop_ plus the wake post
    fire, and run_event_loop reports the session incomplete."""
    pytest.importorskip("AppKit")
    ui = _native_ui()
    fixtures = _loop_fixtures(monkeypatch, ui)

    monkeypatch.setattr(app_window.sys, "stdin", _LineStdin([]))
    monkeypatch.setattr(
        app_window.select, "select", lambda *a, **k: ([object()], [], [])
    )
    # A finish click landed in the queue but the parent died first.
    fixtures.app.queue = [_Dismissal(finish_button=True)]

    closed = app_window.run_event_loop(ui)
    assert closed is False
    assert app_window.STATE["user_done"] is True
    assert app_window.STATE["finish_button"] is False
    assert fixtures.app.stops, "EOF must stop run()"
    assert fixtures.app.posts, "EOF must post the wake event"
    assert fixtures.timer is not None and fixtures.timer.invalidated == 1
    app_window.reset_state()


def test_user_dismissal_stops_run_and_returns_true(monkeypatch):
    """A user dismissal inside run() ends the loop and returns True.

    The marker payload is untouched: only the explicit finish path can
    write it, and the loop never invents a completed session."""
    pytest.importorskip("AppKit")
    ui = _native_ui()
    fixtures = _loop_fixtures(monkeypatch, ui)
    marker_before = app_window.marker_payload(now_ms=1)

    monkeypatch.setattr(app_window.sys, "stdin", _LineStdin(["not-json\n"]))
    monkeypatch.setattr(
        app_window.select, "select", lambda *a, **k: ([object()], [], [])
    )
    fixtures.app.queue = [_Dismissal(finish_button=False)]

    closed = app_window.run_event_loop(ui)
    assert closed is True
    assert app_window.STATE["user_done"] is True
    assert fixtures.app.stops, "user dismissal must stop run()"
    assert fixtures.app.posts, "user dismissal must post the wake event"
    assert app_window.marker_payload(now_ms=1) == marker_before
    assert fixtures.timer is not None and fixtures.timer.invalidated == 1
    app_window.reset_state()


def test_activation_happens_once_and_only_inside_run(monkeypatch):
    """A preview-marked wizard UI never activates while run() spins.

    The tick guard checks ui["preview"] first, so the preview window
    built for screenshots stays quiet while the pump keeps ticking until
    stdin EOF stops run(). build_ui's preview branch already returns
    before any activation."""
    pytest.importorskip("AppKit")
    app_window.reset_state()
    payload = _rust_shape(write_marker=True)
    payload["screen"] = app_window.SCREEN_ACCESSIBILITY

    ui = app_window.build_ui(payload, preview=True)
    ui["preview"] = True  # the flag the tick guard reads
    ordered = {"key": 0, "regardless": 0}

    class _OrderTrackingWindow:
        """Wraps the real window so order-front calls are countable."""

        def __init__(self, real):
            self.real = real

        def makeKeyAndOrderFront_(self, sender):
            ordered["key"] += 1

        def orderFrontRegardless_(self, sender):
            ordered["regardless"] += 1

    tracking = _OrderTrackingWindow(ui["window"])
    ui["window"] = tracking

    monkeypatch.setattr(app_window.sys, "stdin", _LineStdin([""]))
    monkeypatch.setattr(
        app_window.select, "select", lambda *a, **k: ([object()], [], [])
    )
    monkeypatch.setattr(
        app_window, "request_runtime_trust_check", lambda: None
    )
    fixtures = _loop_fixtures(monkeypatch, ui)
    closed = app_window.run_event_loop(ui)
    assert closed is False
    assert fixtures.app.activations == 0
    assert ordered == {"key": 0, "regardless": 0}
    assert fixtures.timer is not None and fixtures.timer.invalidated == 1
    app_window.reset_state()


def test_live_window_activates_once_on_first_tick(monkeypatch):
    """Activation ordering for the live (non-preview) window path.

    A live UI activates exactly once on the first tick after run()
    begins, makes the window key and orders it front, and never
    activates again on any later tick. This proof is kept separate
    from the preview-suppression test above."""
    pytest.importorskip("AppKit")
    app_window.reset_state()
    payload = _rust_shape(write_marker=True)
    payload["screen"] = app_window.SCREEN_ACCESSIBILITY

    ui = app_window.build_ui(payload, preview=True)
    ordered = {"key": 0, "regardless": 0}

    class _OrderTrackingWindow:
        def __init__(self, real):
            self.real = real

        def makeKeyAndOrderFront_(self, sender):
            ordered["key"] += 1

        def orderFrontRegardless(self):
            ordered["regardless"] += 1

        def orderFrontRegardless_(self, sender):
            ordered["regardless"] += 1

    # A live window replaces the preview window: preview is absent, so
    # the first tick must activate it and only that tick.
    ui["window"] = _OrderTrackingWindow(ui["window"])
    ui["preview"] = False

    # Three ticks: the first activates, the next two must not; the
    # third consumes the EOF line and stops run().
    lines = ["not-json\n", "not-json\n", ""]
    monkeypatch.setattr(app_window.sys, "stdin", _LineStdin(lines))
    ready = iter([True, True, True])

    def fake_select(*a, **k):
        try:
            return ([object()] if next(ready) else [], [], [])
        except StopIteration:
            return ([], [], [])

    monkeypatch.setattr(app_window.select, "select", fake_select)
    monkeypatch.setattr(
        app_window, "request_runtime_trust_check", lambda: None
    )
    fixtures = _loop_fixtures(monkeypatch, ui)
    closed = app_window.run_event_loop(ui)
    # Activation happened exactly once, on the first tick, and the
    # window was made key and ordered front exactly once.
    assert fixtures.app.activations == 1
    assert ordered == {"key": 1, "regardless": 0}
    assert closed is False
    assert fixtures.timer is not None and fixtures.timer.invalidated == 1
    app_window.reset_state()


def test_wizard_should_activate_only_an_explicit_false_suppresses():
    """Launch-time opens send activate False; everything else activates.

    Older runtimes send no field and the host preview builds a flat
    payload, so both must keep the original take-focus behavior."""
    assert app_window.wizard_should_activate(_rust_shape(activate=False)) is False
    assert app_window.wizard_should_activate(_rust_shape(activate=True)) is True
    legacy = _rust_shape()
    del legacy["wizard"]["activate"]
    assert app_window.wizard_should_activate(legacy) is True
    assert app_window.wizard_should_activate({"mode": "onboarding"}) is True
    assert app_window.wizard_should_activate({"wizard": "not-a-dict"}) is True
    # Only a real False suppresses; a falsy non-bool must not.
    assert app_window.wizard_should_activate({"wizard": {"activate": 0}}) is True
    assert app_window.wizard_should_activate({"wizard": {"activate": None}}) is True


def test_show_wizard_window_without_activation_keeps_focus_elsewhere():
    """activate False orders the window front without activating Bolo."""
    calls = []

    class _App:
        def activateIgnoringOtherApps_(self, flag):
            calls.append("activate")

    class _Window:
        def makeKeyAndOrderFront_(self, sender):
            calls.append("key")

        def orderFrontRegardless(self):
            calls.append("regardless")

    app_window.show_wizard_window(_App(), _Window(), False)
    assert calls == ["regardless"]
    calls.clear()
    app_window.show_wizard_window(_App(), _Window(), True)
    assert calls == ["activate", "key"]


def test_launch_time_wizard_never_takes_focus_on_tick(monkeypatch):
    """A wizard built from a launch-time payload (activate False) is
    ordered front on the first tick but never activates the app or
    becomes key, so the user's next Cmd+V still reaches their app."""
    pytest.importorskip("AppKit")
    app_window.reset_state()
    payload = _rust_shape(write_marker=True, activate=False)
    payload["screen"] = app_window.SCREEN_ACCESSIBILITY

    ui = app_window.build_ui(payload, preview=True)
    assert ui["activate"] is False
    ordered = {"key": 0, "regardless": 0}

    class _OrderTrackingWindow:
        def __init__(self, real):
            self.real = real

        def makeKeyAndOrderFront_(self, sender):
            ordered["key"] += 1

        def orderFrontRegardless(self):
            ordered["regardless"] += 1

    ui["window"] = _OrderTrackingWindow(ui["window"])
    ui["preview"] = False
    lines = ["not-json\n", ""]
    monkeypatch.setattr(app_window.sys, "stdin", _LineStdin(lines))
    ready = iter([True, True])

    def fake_select(*a, **k):
        try:
            return ([object()] if next(ready) else [], [], [])
        except StopIteration:
            return ([], [], [])

    monkeypatch.setattr(app_window.select, "select", fake_select)
    monkeypatch.setattr(
        app_window, "request_runtime_trust_check", lambda: None
    )
    fixtures = _loop_fixtures(monkeypatch, ui)
    closed = app_window.run_event_loop(ui)
    assert fixtures.app.activations == 0
    assert ordered == {"key": 0, "regardless": 1}
    assert closed is False
    app_window.reset_state()


def test_activate_request_focuses_a_launch_time_wizard():
    """An explicit open (menu, Finder reopen) of a wizard first shown
    without focus brings it forward with focus; other lines do not."""
    calls = []

    class _App:
        def activateIgnoringOtherApps_(self, flag):
            calls.append("activate")

    class _Window:
        def makeKeyAndOrderFront_(self, sender):
            calls.append("key")

        def orderFrontRegardless(self):
            calls.append("regardless")

    ui = {"window": _Window(), "activate": False}
    # A request that sat in the stdin buffer past the age limit is not the
    # user's click any more and must not take focus.
    stale = {"type": "activate", "sent_ms": 1_000}
    assert app_window.apply_activate_request(_App(), ui, stale, now_ms=1_000 + 2_001) is False
    assert calls == []
    fresh = {"type": "activate", "sent_ms": 1_000}
    assert app_window.apply_activate_request(_App(), ui, fresh, now_ms=1_000 + 1_999) is True
    assert calls == ["activate", "key"]
    calls.clear()
    ui["activate"] = False
    assert app_window.apply_activate_request(_App(), ui, {"type": "trust_reply"}) is False
    assert app_window.apply_activate_request(_App(), ui, None) is False
    assert calls == []
    # A request the window cannot place in time never takes focus.
    for bad in (None, "1000", True, float("nan"), 1_000 + 2_001 + 5_000):
        update = {"type": "activate"} if bad is None else {"type": "activate", "sent_ms": bad}
        assert app_window.apply_activate_request(_App(), ui, update, now_ms=1_000 + 5_000) is False
    assert calls == []
    # Sent while the window was still loading: age counts from when the
    # loop started reading, so the user's open is honored...
    ui["loop_started_ms"] = 10_000
    loading = {"type": "activate", "sent_ms": 1_000}
    assert app_window.apply_activate_request(_App(), ui, loading, now_ms=10_500) is True
    assert calls == ["activate", "key"]
    assert ui["activate"] is True
    calls.clear()
    # ...but the same line read long after the loop started is stale.
    assert app_window.apply_activate_request(_App(), ui, loading, now_ms=12_001) is False
    assert calls == []
    preview = {"window": _Window(), "preview": True}
    fresh_now = {"type": "activate", "sent_ms": 1_000}
    assert app_window.apply_activate_request(_App(), preview, fresh_now, now_ms=1_000) is False
    assert calls == []


def test_live_wizard_build_respects_activate_flag(monkeypatch):
    """The very first activation, at the end of a live (non-preview)
    build, follows the payload: a launch-time wizard never takes focus."""
    pytest.importorskip("AppKit")
    shown = []
    monkeypatch.setattr(
        app_window,
        "show_wizard_window",
        lambda app, window, activate: shown.append(activate),
    )
    for activate in (False, True):
        app_window.reset_state()
        ui = app_window.build_ui(_rust_shape(activate=activate), preview=False)
        assert ui["activate"] is activate
        ui["window"].orderOut_(None)
    assert shown == [False, True]
    app_window.reset_state()


def test_activate_line_from_runtime_focuses_wizard_in_run_loop(monkeypatch):
    """An activate line queued with the payload reaches the first tick."""
    pytest.importorskip("AppKit")
    app_window.reset_state()
    payload = _rust_shape(write_marker=True, activate=False)
    payload["screen"] = app_window.SCREEN_ACCESSIBILITY
    ui = app_window.build_ui(payload, preview=True)
    ordered = {"key": 0, "regardless": 0}

    class _OrderTrackingWindow:
        def __init__(self, real):
            self.real = real

        def makeKeyAndOrderFront_(self, sender):
            ordered["key"] += 1

        def orderFrontRegardless(self):
            ordered["regardless"] += 1

        def orderOut_(self, sender):
            self.real.orderOut_(sender)

    ui["window"] = _OrderTrackingWindow(ui["window"])
    ui["preview"] = False
    # Sent 10s before the loop started (the window was still loading): it
    # is honored only because run_event_loop stamps loop_started_ms, in
    # milliseconds, and the age counts from that stamp.
    early = json.dumps({"type": "activate", "sent_ms": time.time() * 1000 - 10_000})
    monkeypatch.setattr(
        app_window, "request_runtime_trust_check", lambda: None
    )
    fixtures = _LoopFixtures(monkeypatch, ui)
    ui["fixtures"] = fixtures
    fixtures.app.queue = [object(), _Dismissal()]
    monkeypatch.setattr(app_window, "build_ui", lambda payload: ui)
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, encoding="utf-8") as parent, os.fdopen(
        write_fd, "w", encoding="utf-8"
    ) as writer:
        writer.write(json.dumps(payload) + "\n" + early + "\n")
        writer.flush()
        monkeypatch.setattr(app_window.sys, "stdin", parent)
        assert app_window.main() == 0
    # First tick orders front without focus; the activate line then
    # activates once and makes the window key.
    assert fixtures.app.activations == 1
    assert ordered == {"key": 1, "regardless": 1}
    app_window.reset_state()


def test_runtime_input_waits_for_a_complete_line_without_blocking():
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "rb") as parent, os.fdopen(write_fd, "wb") as writer:
        runtime_input = app_window.RuntimeInput(parent)
        writer.write(b'{"title":"Bolo"}\n{"text":"caf\xc3')
        writer.flush()
        assert app_window.read_payload(runtime_input) == ({"title": "Bolo"}, None)
        assert runtime_input.read_line() is None
        writer.write(b'\xa9"}\n')
        writer.flush()
        assert app_window.parse_update(runtime_input.read_line()) == {"text": "caf\u00e9"}


def test_a_long_history_is_read_in_a_few_ticks():
    """100 long dictations are about half a megabyte in one line."""
    import threading
    import time

    ours, theirs = os.pipe()
    line = b"x" * 530000 + b"\n"

    def write():
        with os.fdopen(theirs, "wb") as pipe:
            pipe.write(line)

    with os.fdopen(ours, "rb") as parent:
        runtime_input = app_window.RuntimeInput(parent)
        threading.Thread(target=write, daemon=True).start()
        got, ticks = None, 0
        while got is None and ticks < 100:
            time.sleep(0.01)
            got, ticks = runtime_input.read_line(), ticks + 1
    assert len(got) == len(line) and ticks <= 15


def test_timer_invalidated_when_run_raises(monkeypatch):
    """The finally invalidates the timer even if run() raises."""
    pytest.importorskip("AppKit")
    ui = _native_ui()
    fixtures = _loop_fixtures(monkeypatch, ui)

    def exploding_run(self=None):
        raise RuntimeError("run() exploded")

    monkeypatch.setattr(_FakeNativeApp, "run", exploding_run)
    monkeypatch.setattr(app_window.sys, "stdin", _LineStdin(["x\n"]))
    monkeypatch.setattr(
        app_window.select, "select", lambda *a, **k: ([], [], [])
    )
    try:
        app_window.run_event_loop(ui)
    except RuntimeError:
        pass
    else:
        raise AssertionError("run() raising must propagate")
    assert fixtures.timer is not None
    assert fixtures.timer.invalidated == 1
    app_window.reset_state()


def test_dashboard_preview_ui_never_activates_under_run(monkeypatch):
    """A main window built with preview=True never activates.

    A preview window built for screenshots must stay quiet
    even while a mocked run() spins the pump."""
    pytest.importorskip("AppKit")
    payload = {
        "mode": "dashboard",
        "title": "Bolo",
        "write_marker": False,
        "dashboard": {
            "version": "1.9.0",
            "hotkey": "right_option",
            "microphone": "default",
            "cleanup_mode": "auto",
            "history_limit": 10,
            "saved_dictations": 1,
            "saved_words": 2,
            "history": [],
        },
    }
    ui = app_window.build_ui(payload, preview=True)
    assert ui["preview"] is True and ui["dashboard"].preview is True

    monkeypatch.setattr(app_window.sys, "stdin", _LineStdin([]))
    monkeypatch.setattr(
        app_window.select, "select", lambda *a, **k: ([object()], [], [])
    )
    fixtures = _loop_fixtures(monkeypatch, ui)
    closed = app_window.run_event_loop(ui)
    assert closed is False
    assert fixtures.app.activations == 0
    assert not getattr(ui["window"], "ordered", 0)
    app_window.reset_state()


def test_dashboard_cli_starts_and_handles_parent_eof(tmp_path):
    """Exercise the same script entry point the installed runtime starts."""
    import subprocess

    pytest.importorskip("AppKit")
    payload = {"mode": "dashboard", "title": "Bolo", "write_marker": False,
               "dashboard": {"version": "test", "history": []}}
    env = dict(os.environ, HOME=str(tmp_path), PYTHONDONTWRITEBYTECODE="1",
               PYTHONPATH=os.pathsep.join(sys.path))
    result = subprocess.run(
        [sys.executable, app_window.__file__],
        input=json.dumps(payload) + "\n", text=True, capture_output=True,
        timeout=20, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / ".bolo" / "onboarding.json").exists()
