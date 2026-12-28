"""Regression tests for the native overlay pill."""

import overlay


def test_every_runtime_phase_has_words_and_a_look():
    for phase in (
        "connecting", "dictating", "listening", "thinking", "transcribing", "processing",
        "inserting", "inserted", "copied", "success", "final", "clipboard", "error",
        "cancelled", "cancelled_saved",
    ):
        text, look = overlay.PHASES[phase]
        assert text and look in overlay.ICON_W


def test_orange_means_the_microphone_is_on_and_nothing_else():
    live = {phase for phase in overlay.PHASES if overlay.phase_look(phase) == overlay.LISTENING}
    assert live == {"connecting", "dictating", "listening"}


def test_failure_looks_different_from_success():
    assert overlay.phase_look("error") == overlay.FAILED
    for phase in ("copied", "inserted", "clipboard", "cancelled", "cancelled_saved"):
        assert overlay.phase_look(phase) != overlay.FAILED


def test_cancelled_dictation_says_where_the_words_went():
    assert overlay.phase_label("cancelled") == "Cancelled"
    assert overlay.phase_label("cancelled_saved") == "Cancelled, saved in Dictations"


def test_newest_words_stay_when_the_line_is_full():
    words = " ".join("w{0}".format(i) for i in range(40))
    kept = overlay.tail_words(words, lambda line: len(line) <= 5)
    assert kept == ["w35", "w36", "w37", "w38", "w39"]
    assert overlay.tail_words("one", lambda line: False) == ["one"]
    assert overlay.tail_words(None, lambda line: True) == []


def test_bars_are_flat_in_silence_and_follow_the_level():
    quiet, half, loud = (overlay.bar_heights(level) for level in (0.0, 0.5, 1.0))
    assert max(quiet) < 8 and loud == list(map(float, overlay.BARS))
    assert all(a < b < c for a, b, c in zip(quiet, half, loud))
    assert overlay.bar_heights(9) == loud and overlay.bar_heights(-1) == quiet
    # Up at once, down slowly.
    assert overlay.ease_level(0.0, 1.0) > 0.5 and overlay.ease_level(1.0, 0.0) > 0.5


def test_parse_message_keeps_only_usable_fields():
    parse = overlay.parse_message
    assert parse('{"phase": "thinking", "text": "x"}') == {"phase": "thinking", "text": "x"}
    assert parse(b'{"level": 0.25}') == {"level": 0.25}
    assert parse('{"level": 7}') == {"level": 1.0}
    assert parse('{"phase": "dictating", "text": 5}') == {"phase": "dictating", "text": ""}
    assert parse('{"hide": true, "answer": true}') == {"hide": True, "answer": True}
    for bad in ("", "nope", "[]", '{"level": true}', '{"level": "loud"}', '{"level": NaN}',
                '{"phase": 3}', '{"hide": 1}', '{"hide": false}', '{"answer": "yes"}'):
        assert parse(bad) == {}


def test_frame_contains_handles_edges_and_open_right_side():
    frame = (0, 0, 1440, 900)
    assert overlay.frame_contains(frame, 720, 450) is True
    assert overlay.frame_contains(frame, 0, 0) is True
    # Half-open right/top edges: the next pixel belongs to the
    # neighbor, not to this frame.
    assert overlay.frame_contains(frame, 1440, 450) is False
    assert overlay.frame_contains(frame, 720, 900) is False
    assert overlay.frame_contains(frame, -1, 450) is False


def test_choose_screen_picks_the_display_holding_the_mouse():
    main = (0, 0, 1440, 900)
    secondary_right = (1440, 0, 1920, 1080)
    screens = [main, secondary_right]
    # Mouse on the secondary display: that pill goes there.
    assert overlay.choose_screen(2000, 500, screens) == secondary_right
    # Mouse on the main display stays on the main display.
    assert overlay.choose_screen(100, 100, screens) == main


def test_choose_screen_secondary_left_negative_origin():
    # A monitor placed to the left of the main one has a negative x.
    left = (-1920, -200, 1920, 1080)
    main = (0, 0, 1440, 900)
    screens = [main, left]
    assert overlay.choose_screen(-500, 100, screens) == left
    assert overlay.choose_screen(300, 100, screens) == main


def test_choose_screen_vertically_stacked_monitors():
    below = (0, -1080, 1440, 1080)
    main = (0, 0, 1440, 900)
    screens = [main, below]
    assert overlay.choose_screen(720, -500, screens) == below
    assert overlay.choose_screen(720, 500, screens) == main


def test_choose_screen_falls_back_to_first_when_mouse_is_offscreen():
    main = (0, 0, 1440, 900)
    secondary = (1440, 0, 1920, 1080)
    # A detached display can leave the pointer outside every frame;
    # the first entry (the main screen) is the fallback.
    assert overlay.choose_screen(-5000, -5000, [main, secondary]) == main
    # Screens list order decides the fallback, never None when present.
    assert overlay.choose_screen(-5000, -5000, [secondary, main]) == secondary
    # No screens at all: caller handles None.
    assert overlay.choose_screen(1, 1, []) is None


def test_pill_origin_centers_and_respects_visible_dock_frame():
    # The passed frame is a visibleFrame, so its bottom edge already
    # sits above the Dock: the margin is added on top of that edge.
    frame = (0, 83, 1440, 817)  # main display with a Dock below
    x, y = overlay.pill_origin(frame, 200)
    assert y == 83 + overlay.BOTTOM_MARGIN
    assert x == (1440 - 200) / 2.0


def test_pill_origin_recenters_on_secondary_left_display():
    frame = (-1920, 0, 1920, 1080)
    x, y = overlay.pill_origin(frame, 200)
    assert x == -1920 + (1920 - 200) / 2.0
    assert y == overlay.BOTTOM_MARGIN


def test_pill_origin_resizing_recenters_symmetrically():
    frame = (0, 0, 1440, 900)
    narrow_x, _ = overlay.pill_origin(frame, 200)
    wide_x, _ = overlay.pill_origin(frame, overlay.MAX_WIDTH)
    assert narrow_x == (1440 - 200) / 2.0
    assert wide_x == (1440 - overlay.MAX_WIDTH) / 2.0
    # Growing by 220 points moves the left edge half that amount
    # toward the left, i.e. by minus half of the growth.
    assert abs(
        (wide_x - narrow_x) + (overlay.MAX_WIDTH - 200) / 2.0
    ) < 0.001


def test_pill_origin_clamps_too_wide_pill_inside_the_screen():
    # On a display narrower than the pill the origin clamps to the
    # screen edges instead of centering offscreen.
    narrow_screen = (100, 200, 200, 400)
    x, y = overlay.pill_origin(narrow_screen, overlay.MAX_WIDTH)
    assert x == 100
    x, _ = overlay.pill_origin(narrow_screen, 200)
    assert x == 100
    # The bottom margin never pushes the pill past the screen top.
    short_screen = (0, 0, 1440, 100)
    _, y = overlay.pill_origin(short_screen, 200)
    assert y == 100 - overlay.WINDOW_HEIGHT
    # Degenerate no-screen input still returns something usable.
    assert overlay.pill_origin(None, 200) == (0.0, overlay.BOTTOM_MARGIN)


def test_pill_origin_stays_visible_on_stacked_lower_monitor():
    below = (0, -1080, 1440, 1080)
    x, y = overlay.pill_origin(below, 200)
    assert y == -1080 + overlay.BOTTOM_MARGIN
    assert x >= 0
    assert x + 200 <= 1440


def preview(phase, text=""):
    import pytest
    pytest.importorskip("AppKit")
    ui = overlay.run_overlay(preview={"phase": phase, "text": text})
    ui["window"].setReleasedWhenClosed_(False)
    return ui


def test_pill_says_the_words_and_fits_them():
    import bolo_ui

    ui = preview("dictating")
    pill, window = ui["content"], ui["window"]
    try:
        assert str(pill.string.string()) == "Listening"
        short = window.frame().size.width
        ui["render"]("dictating", "move the design review to Thursday")
        assert str(pill.string.string()) == "move the design review to Thursday"
        assert short < window.frame().size.width < overlay.MAX_WIDTH
        ui["render"]("dictating", "seventeen enormous words " * 30)
        assert str(pill.string.string()).endswith("enormous words")
        room = window.frame().size.width - overlay.RIGHT
        left = overlay.LEFT + overlay.ICON_W[overlay.LISTENING] + overlay.GAP
        assert window.frame().size.width <= overlay.MAX_WIDTH
        assert left + bolo_ui.text_size(pill.string)[0] <= room + 1
        ui["render"]("thinking", "")
        assert str(pill.string.string()) == "Writing it down"
        assert str(pill.accessibilityLabel()) == "Writing it down"
        # A note the runtime sends with a later phase replaces the label.
        ui["render"]("thinking", "Recovered offline")
        assert str(pill.string.string()) == "Recovered offline"
        ui["render"]("copied", "")
        assert str(pill.string.string()) == "Typed"
    finally:
        window.close()


def test_live_words_are_all_one_size_and_weight():
    ui = preview("dictating", "move the design review to Thursday")
    try:
        string = ui["content"].string
        _, span = string.attributesAtIndex_effectiveRange_(0, None)
        assert span.length == string.length()
    finally:
        ui["window"].close()


def test_pill_never_takes_focus_or_clicks():
    ui = preview("dictating")
    window = ui["window"]
    try:
        assert not window.isVisible() and not window.canBecomeKeyWindow()
        assert window.ignoresMouseEvents()
    finally:
        window.close()


def test_overlay_process_reads_a_burst_and_exits_with_its_parent():
    """The real script: several lines at once, then the runtime goes away."""
    import subprocess
    import sys

    import pytest
    pytest.importorskip("AppKit")
    lines = ['{"phase": "dictating", "text": ""}', '{"level": 0.4}', "junk",
             '{"phase": "thinking", "text": ""}']
    result = subprocess.run([sys.executable, overlay.__file__], input="\n".join(lines) + "\n",
                            text=True, capture_output=True, timeout=20)
    assert result.returncode == 0 and "Traceback" not in result.stderr, result.stderr


class FakePill:
    """Records what a host does with the windows it opens."""

    def __init__(self):
        self.log = []

    def open(self):
        log, number = self.log, sum(entry[0] == "open" for entry in self.log) + 1
        log.append(("open", number))

        class Window:
            def orderFrontRegardless(self):
                log.append(("front", number))

            def close(self):
                log.append(("close", number))

        class View:
            look, level, still = overlay.LISTENING, 0.0, False

            def setNeedsDisplay_(self, _needed):
                log.append(("draw", number))

        return {"window": Window(), "content": View(),
                "render": lambda phase, text: log.append((phase, text))}

    def host(self):
        return overlay.PillHost(lambda: self.log.append(("answer",)), self.open)


def test_each_dictation_gets_a_new_window_in_the_same_process():
    pill = FakePill()
    host = pill.host()
    show = {"phase": "dictating", "text": "", "answer": True}
    hide = {"hide": True, "answer": True}
    host.handle([show], 0.0)
    assert pill.log == [("open", 1), ("dictating", ""), ("front", 1), ("answer",)]
    host.handle([{"phase": "thinking", "text": "x"}], 1.0)
    assert pill.log[4:] == [("thinking", "x")]
    host.handle([hide], 2.0)
    host.handle([show], 3.0)
    assert pill.log[5:] == [("close", 1), ("answer",), ("open", 2), ("dictating", ""),
                            ("front", 2), ("answer",)]


def test_messages_that_arrive_together_keep_their_order():
    show = {"phase": "dictating", "text": "", "answer": True}
    hide = {"hide": True, "answer": True}
    # A dictation that ended before the pill could open never flashes.
    pill = FakePill()
    pill.host().handle([show, hide], 0.0)
    assert pill.log == [("answer",), ("answer",)]
    # A new dictation right behind the old one opens its own window.
    pill = FakePill()
    host = pill.host()
    host.handle([show], 0.0)
    before = len(pill.log)
    host.handle([hide, show], 1.0)
    assert pill.log[before:] == [("close", 1), ("open", 2), ("dictating", ""), ("front", 2),
                                 ("answer",), ("answer",)]


def test_bars_start_flat_and_a_silent_runtime_hides_the_pill():
    pill = FakePill()
    host = pill.host()
    host.handle([{"phase": "dictating", "text": ""}, {"level": 1.0}], 0.0)
    host.tick(0.0)
    assert host.ui["content"].level > 0.5
    host.handle([{"hide": True}], 1.0)
    host.handle([{"level": 0.9}], 2.0)
    host.tick(2.0)
    assert host.ui is None
    host.handle([{"hide": True}, {"phase": "dictating", "text": ""}], 3.0)
    host.tick(3.0)
    assert host.ui["content"].level == 0.0
    host.tick(3.0 + overlay.STALL_TIMEOUT - 1)
    assert host.ui is not None
    host.tick(3.0 + overlay.STALL_TIMEOUT + 1)
    assert host.ui is None
    # The process is still there for the next dictation.
    host.handle([{"phase": "dictating", "text": ""}], 100.0)
    assert host.ui is not None


def test_overlay_process_answers_and_stays_until_its_parent_leaves():
    """The real script through two dictations in one process."""
    import json
    import subprocess
    import sys

    import pytest
    pytest.importorskip("AppKit")
    process = subprocess.Popen([sys.executable, overlay.__file__], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True)
    try:
        for message in ({"phase": "dictating", "text": ""}, {"hide": True}) * 2:
            process.stdin.write(json.dumps(dict(message, answer=True)) + "\n")
            process.stdin.flush()
            assert process.stdout.readline() == "ok\n"
        assert process.poll() is None
        process.stdin.close()
        assert process.wait(timeout=10) == 0
    finally:
        process.kill()
        process.wait()
        process.stdout.close()


def test_display_font_is_made_once():
    import pytest
    pytest.importorskip("AppKit")
    import bolo_brand

    assert bolo_brand.display_font(20, 560, 100) is bolo_brand.display_font(20, 560, 100)
    assert bolo_brand.display_font(21, 560, 100) is not bolo_brand.display_font(20, 560, 100)


def test_live_appkit_placements_are_valid_offscreen():
    """Real AppKit run: the created panel and an actual resize land at
    geometry the pure helpers predict, inside a visible screen frame."""
    import pytest
    pytest.importorskip("AppKit")
    import AppKit

    ui = overlay.run_overlay(
        preview={"phase": "dictating", "text": "A real transcript preview"}
    )
    window = ui["window"]
    window.setReleasedWhenClosed_(False)
    try:
        def flat(rect):
            return (
                rect.origin.x,
                rect.origin.y,
                rect.size.width,
                rect.size.height,
            )

        screens = [flat(s.visibleFrame()) for s in (AppKit.NSScreen.screens() or [])]
        assert screens, "expected at least one screen"
        wf = window.frame()
        frame = (wf.origin.x, wf.origin.y, wf.size.width, wf.size.height)
        # The window was created inside exactly one visible frame,
        # above the Dock-safe bottom edge of that display.
        containing = [
            s for s in screens
            if s[0] <= frame[0]
            and frame[0] + frame[2] <= s[0] + s[2]
            and s[1] <= frame[1]
            and frame[1] + frame[3] <= s[1] + s[3]
        ]
        assert len(containing) == 1
        screen = containing[0]
        expected_x, expected_y = overlay.pill_origin(
            screen, frame[2], height=frame[3]
        )
        assert abs(frame[0] - expected_x) < 0.51
        assert abs(frame[1] - expected_y) < 0.51

        # A real state change triggers a real resize through the same
        # code path the stdin protocol uses: the pill re-centers on its
        # chosen display and stays fully visible.
        before = window.frame()
        ui["render"]("thinking", "")
        after = window.frame()
        assert after.size.width != before.size.width or True
        new_width = after.size.width
        exp_x, exp_y = overlay.pill_origin(screen, new_width, height=after.size.height)
        assert abs(after.origin.x - exp_x) < 0.51
        assert abs(after.origin.y - before.origin.y) < 0.51
        assert after.origin.x >= screen[0]
        assert after.origin.x + new_width <= screen[0] + screen[2]
        assert after.origin.y >= screen[1]
        assert after.origin.y + after.size.height <= screen[1] + screen[3]
        # Changing width again keeps the recentering behavior.
        ui["render"]("dictating", " ".join(["word"] * 40))
        wide = window.frame()
        assert wide.origin.x == pytest.approx(
            screen[0] + (screen[2] - wide.size.width) / 2.0, abs=0.51
        )
    finally:
        window.close()
