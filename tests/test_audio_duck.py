"""Protocol and restore rules for the CoreAudio duck helper."""

import ctypes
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


class FakeMicCore:
    """Core Audio's process objects in memory: `(status, entries)`."""

    def __init__(self, entries, status=0):
        self.entries = entries
        self.status = status

    def input_processes(self):
        return self.status, self.entries


RUNTIME = 500
HELPER = 501
# pid -> parent pid; 600 is a Python helper the runtime launched, 610 is a
# process that helper started, 900 is Zoom under launchd.
PARENTS = {HELPER: RUNTIME, 600: RUNTIME, 610: 600, RUNTIME: 1, 900: 1}


def mic_check(entries, status=0):
    return audio_duck.MicCheck(
        FakeMicCore(entries, status), {RUNTIME, HELPER}, PARENTS.get
    )


class FakeProcessCore(audio_duck.CoreAudio):
    """The real process scan over in-memory process objects:
    `{pid: (running_input, input_device_count, device_list_status)}`."""

    def __init__(self, processes):
        self.processes = processes
        self._lib = self

    def _process_objects(self):
        return 0, list(self.processes)

    def _bundle_id(self, process):
        return "app.%d" % process

    def _read(self, object_id, selector, value):
        if selector == audio_duck.PROCESS_PID:
            value.value = object_id
        else:
            assert selector == audio_duck.PROCESS_IS_RUNNING_INPUT
            value.value = self.processes[object_id][0]
        return 0

    def AudioObjectGetPropertyDataSize(self, object_id, address, _qualifier_size,
                                       _qualifier, size):
        asked = address._obj
        assert asked.selector == audio_duck._fourcc("pdv#")
        assert asked.scope == audio_duck._fourcc("inpt")
        _running, devices, status = self.processes[object_id]
        size._obj.value = devices * ctypes.sizeof(ctypes.c_uint32)
        return status


def test_running_input_without_an_input_device_is_not_a_mic_user():
    # MediaRemoteUIService: running input for hours, no input device.
    core = FakeProcessCore({74: (1, 0, 0)})
    assert core.input_processes() == (0, [])


def test_running_input_with_an_input_device_is_a_mic_user():
    core = FakeProcessCore({74: (1, 0, 0), 90: (1, 1, 0), 91: (0, 1, 0)})
    assert core.input_processes() == (0, [(90, "app.90")])


def test_an_unreadable_device_list_still_counts_as_a_mic_user():
    core = FakeProcessCore({90: (1, 0, 2003332927)})
    assert core.input_processes() == (0, [(90, "app.90")])


def test_no_capturing_process_is_idle():
    assert mic_check([]).reply() == "ok idle"


def test_bolo_runtime_capture_alone_is_idle():
    # The runtime's own recording is already running when the duck starts.
    assert mic_check([(RUNTIME, "com.a692570.bolo")]).reply() == "ok idle"


def test_python_helpers_bolo_launched_are_excluded_by_pid():
    entries = [(HELPER, "com.apple.python3"), (600, "com.apple.python3"),
               (610, "")]
    assert mic_check(entries).reply() == "ok idle"


def test_another_app_capturing_reports_its_bundle_id():
    entries = [(RUNTIME, "com.a692570.bolo"), (900, "us.zoom.xos")]
    assert mic_check(entries).reply() == "ok in_use us.zoom.xos"


def test_an_unrelated_python_capturing_is_not_mistaken_for_bolo():
    # Same bundle ID as Bolo's helpers, but not descended from the runtime.
    entries = [(777, "com.apple.python3")]
    assert mic_check(entries).reply() == "ok in_use com.apple.python3"


def test_several_apps_are_listed_once_each_in_order():
    entries = [(900, "us.zoom.xos"), (901, "com.google.Chrome.helper"),
               (902, "us.zoom.xos")]
    assert (
        mic_check(entries).reply()
        == "ok in_use us.zoom.xos,com.google.Chrome.helper"
    )


def test_unreadable_pid_counts_as_another_process():
    assert mic_check([(None, "com.tinyspeck.slackmacgap")]).reply() == (
        "ok in_use com.tinyspeck.slackmacgap"
    )


def test_missing_bundle_id_falls_back_to_pid_and_is_log_safe():
    assert mic_check([(903, "")]).reply() == "ok in_use pid:903"
    assert mic_check([(None, "")]).reply() == "ok in_use unknown"
    assert mic_check([(904, "odd id,with space")]).reply() == (
        "ok in_use odd_id_with_space"
    )


def test_unavailable_process_list_reports_mic_unavailable():
    # Before macOS 14.2 the property is unknown ('who?' = 2003332927).
    assert mic_check(None, status=2003332927).reply() == (
        "err mic_unavailable 2003332927"
    )


def test_ancestor_walk_stops_on_loops_and_unknown_parents():
    looping = {700: 701, 701: 700}
    assert not audio_duck.is_bolo_process(700, {RUNTIME}, looping.get)
    assert not audio_duck.is_bolo_process(800, {RUNTIME}, {}.get)
    assert audio_duck.is_bolo_process(610, {RUNTIME}, PARENTS.get)


def test_bolo_pids_prefer_the_runtime_pid_from_the_environment():
    assert audio_duck.bolo_pids({"BOLO_PARENT_PID": "42"}, 7, 8) == {7, 42}
    assert audio_duck.bolo_pids({}, 7, 8) == {7, 8}
    assert audio_duck.bolo_pids({"BOLO_PARENT_PID": "junk"}, 7, 8) == {7, 8}
    assert audio_duck.bolo_pids({"BOLO_PARENT_PID": "0"}, 7, 8) == {7, 8}


def test_mic_protocol_line_and_missing_check():
    ducker = audio_duck.Ducker(FakeCore())
    check = mic_check([(900, "us.zoom.xos")])
    assert audio_duck.handle_line(ducker, "mic\n", check) == (
        "ok in_use us.zoom.xos"
    )
    assert audio_duck.handle_line(ducker, "mic\n") == "err mic_unavailable 0"


def test_mic_check_never_ducks():
    core = FakeCore()
    ducker = audio_duck.Ducker(core)
    out = io.StringIO()
    audio_duck.serve(ducker, io.StringIO("mic\n"), out, mic_check([]))
    assert out.getvalue() == "ok idle\n"
    assert core.calls == []
