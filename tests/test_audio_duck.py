"""Protocol and restore rules for the CoreAudio duck helper."""

import io

import audio_duck


class FakeCore:
    """CoreAudio in memory: records every duck call and can fail on demand."""

    def __init__(self, device=7, duck_status=0):
        self.device = device
        self.duck_status = duck_status
        self.calls = []

    def default_output_device(self):
        return self.device

    def duck(self, device, level):
        self.calls.append((device, level))
        return self.duck_status


def test_duck_then_unduck_restores_the_same_device_to_full_level():
    core = FakeCore(device=7)
    ducker = audio_duck.Ducker(core)
    assert ducker.duck(0.02) == "ok 7"
    core.device = 9  # the default output changed mid-recording
    assert ducker.unduck() == "ok 7"
    assert core.calls == [(7, 0.02), (7, 1.0)]


def test_second_duck_is_ignored_so_the_first_restore_stays_exact():
    core = FakeCore()
    ducker = audio_duck.Ducker(core)
    ducker.duck(0.02)
    assert ducker.duck(0.5) == "skip already_ducked"
    assert core.calls == [(7, 0.02)]


def test_unduck_without_a_duck_does_nothing():
    core = FakeCore()
    assert audio_duck.Ducker(core).unduck() == "skip not_ducked"
    assert core.calls == []


def test_no_output_device_skips_without_calling_coreaudio():
    core = FakeCore(device=None)
    assert audio_duck.Ducker(core).duck(0.02) == "skip no_output_device"
    assert core.calls == []


def test_failed_duck_reports_the_status_and_leaves_nothing_to_restore():
    core = FakeCore(duck_status=-50)
    ducker = audio_duck.Ducker(core)
    assert ducker.duck(0.02) == "err duck -50"
    assert ducker.ducked_device is None
    assert ducker.unduck() == "skip not_ducked"


def test_level_is_clamped_into_zero_to_one():
    core = FakeCore()
    ducker = audio_duck.Ducker(core)
    ducker.duck(7.0)
    assert core.calls == [(7, 1.0)]
    assert audio_duck.clamp_level(-3.0) == 0.0


def test_protocol_lines_map_to_replies():
    ducker = audio_duck.Ducker(FakeCore())
    assert audio_duck.handle_line(ducker, "duck 0.02\n") == "ok 7"
    assert audio_duck.handle_line(ducker, "unduck\n") == "ok 7"
    assert audio_duck.handle_line(ducker, "duck nope\n") == "err bad_level 0"
    assert audio_duck.handle_line(ducker, "duck\n") == "err bad_level 0"
    assert audio_duck.handle_line(ducker, "\n") == "err empty 0"
    assert audio_duck.handle_line(ducker, "boom\n") == "err unknown_command 0"
    assert audio_duck.handle_line(ducker, "quit\n") is None


def test_stdin_closing_restores_audio():
    # The runtime died mid-recording: EOF must unduck before the helper exits.
    core = FakeCore()
    ducker = audio_duck.Ducker(core)
    out = io.StringIO()
    audio_duck.serve(ducker, io.StringIO("duck 0.02\n"), out)
    assert out.getvalue() == "ok 7\n"
    assert core.calls == [(7, 0.02), (7, 1.0)]


def test_quit_restores_audio_and_stops_reading():
    core = FakeCore()
    ducker = audio_duck.Ducker(core)
    out = io.StringIO()
    audio_duck.serve(ducker, io.StringIO("duck 0.02\nquit\nduck 0.02\n"), out)
    assert out.getvalue() == "ok 7\n"
    assert core.calls == [(7, 0.02), (7, 1.0)]
