"""Exercise modifier polling and event callbacks without starting the event loop."""

import ast
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def load_modifier_checks(hotkey, flags):
    tree = ast.parse((Path(__file__).resolve().parents[1] / "hotkey.py").read_text())
    names = {"KEYCODE_MAP", "TARGET_KEYCODE", "USE_FLAGS_CHANGED"}
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name)
            and (target.id.startswith("NX_") or target.id in names)
            for target in node.targets
        ):
            nodes.append(node)
    nodes.extend(
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
        and node.name in {"is_hotkey_down", "flags_changed"}
    )
    states = []
    namespace = {
        "HOTKEY": hotkey,
        "state": False,
        "CGEventSourceFlagsState": lambda _source: flags,
        # Model a source that reports the general modifier down for its key code.
        "CGEventSourceKeyState": lambda _source, _key: bool(flags),
        "kCGEventSourceStateCombinedSessionState": 0,
        "set_state": lambda state, event: states.append(state),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "hotkey.py", "exec"), namespace)
    return namespace, states


# Values checked against Apple's SDK IOKit/hidsystem/IOLLEvent.h.
@pytest.mark.parametrize("hotkey, own_mask, opposite_mask", [
    ("left_option", 0x20, 0x40),
    ("right_option", 0x40, 0x20),
    ("right_shift", 0x04, 0x02),
    ("right_control", 0x2000, 0x01),
])
def test_modifier_polling_distinguishes_keyboard_sides(hotkey, own_mask, opposite_mask):
    for flags, expected in [(0, False), (opposite_mask, False),
                            (own_mask, True), (own_mask | opposite_mask, True)]:
        namespace, _states = load_modifier_checks(hotkey, flags)
        assert namespace["is_hotkey_down"]() is expected


def test_other_modifier_event_does_not_release_held_left_option():
    namespace, states = load_modifier_checks("left_option", 0x20 | 0x40)
    event = SimpleNamespace(keyCode=lambda: 61, modifierFlags=lambda: 0x20 | 0x40)
    namespace["flags_changed"](event)
    assert states == [True]


def test_right_option_event_does_not_activate_left_option():
    namespace, states = load_modifier_checks("left_option", 0x40)
    event = SimpleNamespace(keyCode=lambda: 61, modifierFlags=lambda: 0x40)
    namespace["flags_changed"](event)
    assert states == [False]


def test_native_edges_suppress_duplicates_and_poll_recovers_release():
    tree = ast.parse((Path(__file__).resolve().parents[1] / "hotkey.py").read_text())
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef)
             and n.name in {"set_state", "recheck_os_state"}]
    clock = SimpleNamespace(now=1.0)
    sent = []
    scope = dict(
        ACTION="dictation", state=False, last_recheck_at=0, RECHECK_INTERVAL=0.02,
        RECHECK_REQUIRED_SAMPLES=4, pending_recheck_state=None, pending_recheck_count=0,
        time=SimpleNamespace(monotonic=lambda: clock.now, time_ns=lambda: int(clock.now * 1e9)),
        NSProcessInfo=SimpleNamespace(processInfo=lambda: SimpleNamespace(systemUptime=lambda: 1)),
        emit=lambda *args: sent.append(args), is_hotkey_down=lambda: False,
        sys=SimpleNamespace(stderr=None),
    )
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "hotkey.py", "exec"), scope)
    event = SimpleNamespace(timestamp=lambda: 0.875)
    scope["set_state"](True, event)
    scope["set_state"](True, event)
    for clock.now in (1, 1.03, 1.06):
        scope["recheck_os_state"]()
    assert sent == [("press", 875, "native")]
    clock.now = 1.09
    scope["recheck_os_state"]()
    scope["set_state"](False, event)
    assert sent[-1] == ("release", 1000, "poll")
    assert len(sent) == 2
    scope["ACTION"] = "paste_last"
    scope["set_state"](True, event)
    scope["set_state"](False, event)
    assert [e[0] for e in sent] == ["press", "release", "paste_last"]


def load_escape_functions(hotkey="left_option"):
    tree = ast.parse((Path(__file__).resolve().parents[1] / "hotkey.py").read_text())
    names = {"ESCAPE_KEYCODE", "HELD_ESCAPE_MODIFIER"}
    nodes = [
        node for node in tree.body
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name)
            and (target.id.startswith("CARBON_") or target.id in names)
            for target in node.targets
        )
    ]
    nodes.extend(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in {
            "escape_modifier_sets", "apply_escape_arming_line", "read_escape_arming",
            "sync_escape_hotkey", "escape_pressed",
        }
    )
    sent = []
    namespace = {
        "HOTKEY": hotkey, "json": json, "sys": sys, "escape_wanted": False,
        "escape_applied": False, "escape_registered": False, "escape_hotkey": None,
        "time": SimpleNamespace(time_ns=lambda: 5_000_000),
        "emit": lambda *args: sent.append(args),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "hotkey.py", "exec"), namespace)
    return namespace, sent


class FakeEscapeHotKey:
    def __init__(self, works=True):
        self.works = works
        self.calls = []

    def register(self, modifier_sets):
        self.calls.append(("register", modifier_sets))
        return self.works

    def unregister(self):
        self.calls.append(("unregister",))


# Carbon modifier bits checked against Apple's SDK HIToolbox/Events.h.
@pytest.mark.parametrize("hotkey, expected", [
    ("left_option", [0, 0x800]),
    ("right_option", [0, 0x800]),
    ("right_control", [0, 0x1000]),
    ("right_shift", [0, 0x200]),
    ("fn", [0]),
    ("f13", [0]),
    ("caps_lock", [0]),
])
def test_escape_is_taken_alone_and_with_the_held_dictation_modifier(hotkey, expected):
    namespace, _sent = load_escape_functions(hotkey)
    assert namespace["ESCAPE_KEYCODE"] == 0x35
    sets = namespace["escape_modifier_sets"](hotkey)
    assert sets == expected
    # Command is never registered, so Command-Option-Escape stays Force Quit.
    assert all(not modifiers & 0x100 for modifiers in sets)


def test_escape_is_registered_only_while_the_runtime_arms_it():
    namespace, sent = load_escape_functions()
    fake = FakeEscapeHotKey()
    namespace["escape_hotkey"] = fake

    namespace["sync_escape_hotkey"]()
    namespace["escape_pressed"]()
    assert fake.calls == []
    assert sent == []

    namespace["apply_escape_arming_line"]('{"escape": true}\n')
    namespace["sync_escape_hotkey"]()
    namespace["sync_escape_hotkey"]()
    assert fake.calls == [("register", [0, 0x800])]
    namespace["escape_pressed"]()
    assert sent == [("cancel", 5, "native")]

    namespace["apply_escape_arming_line"]('{"escape": false}\n')
    namespace["sync_escape_hotkey"]()
    assert fake.calls[-1] == ("unregister",)
    assert namespace["escape_registered"] is False
    namespace["escape_pressed"]()
    assert len(sent) == 1


def test_bad_arming_lines_change_nothing():
    namespace, _sent = load_escape_functions()
    namespace["apply_escape_arming_line"]('{"escape": true}')
    for line in ("not json", "[]", '{"escape": "yes"}', "{}"):
        namespace["apply_escape_arming_line"](line)
        assert namespace["escape_wanted"] is True


def test_closed_runtime_pipe_gives_escape_back():
    namespace, _sent = load_escape_functions()
    fake = FakeEscapeHotKey()
    namespace["escape_hotkey"] = fake
    namespace["read_escape_arming"](['{"escape": true}\n'])
    assert namespace["escape_wanted"] is False
    namespace["apply_escape_arming_line"]('{"escape": true}')
    namespace["sync_escape_hotkey"]()
    namespace["read_escape_arming"]([])
    namespace["sync_escape_hotkey"]()
    assert fake.calls == [("register", [0, 0x800]), ("unregister",)]


def test_failed_registration_is_tried_once_per_arming_and_never_emits():
    namespace, sent = load_escape_functions()
    fake = FakeEscapeHotKey(works=False)
    namespace["escape_hotkey"] = fake
    namespace["apply_escape_arming_line"]('{"escape": true}')
    namespace["sync_escape_hotkey"]()
    namespace["sync_escape_hotkey"]()
    namespace["escape_pressed"]()
    assert sent == []
    assert namespace["escape_registered"] is False
    assert fake.calls == [("register", [0, 0x800])]
    namespace["apply_escape_arming_line"]('{"escape": false}')
    namespace["sync_escape_hotkey"]()
    namespace["apply_escape_arming_line"]('{"escape": true}')
    namespace["sync_escape_hotkey"]()
    assert fake.calls[-1] == ("register", [0, 0x800])
