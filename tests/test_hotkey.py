"""Exercise modifier polling and event callbacks without starting the event loop."""

import ast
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
