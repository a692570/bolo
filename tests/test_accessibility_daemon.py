"""Protocol tests for accessibility_daemon.py, Bolo's persistent helper.

Drives the real daemon over its line-delimited JSON protocol using the same
interpreter Bolo launches (BOLO_PYTHON, then ~/.bolo/venv, then the test
interpreter). If none can load pyobjc the module skips instead of failing.

No accessibility permission is needed for the protocol plumbing: ping,
trust_check, read_context, error, malformed-line, and stop paths never mutate
the user's apps. Requests that genuinely mutate the frontmost app (paste,
select_before_caret) only run when BOLO_DAEMON_AX_TESTS=1 is set, because they
perform a real Cmd+V into whatever is focused at the time.
"""

import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DAEMON = REPO_ROOT / "accessibility_daemon.py"
COLD_START_TIMEOUT = 10.0


def _helper_interpreter():
    """First interpreter that can import Bolo's macOS helper packages."""
    candidates = []
    if os.environ.get("BOLO_PYTHON"):
        candidates.append(Path(os.environ["BOLO_PYTHON"]))
    candidates.append(Path.home() / ".bolo" / "venv" / "bin" / "python3")
    candidates.append(Path(sys.executable))
    for candidate in candidates:
        if not candidate.exists():
            continue
        probe = subprocess.run(
            [str(candidate), "-c", "import objc, AppKit, ApplicationServices, Quartz"],
            capture_output=True,
            timeout=30,
            check=False,
        )
        if probe.returncode == 0:
            return str(candidate)
    return None


INTERPRETER = _helper_interpreter()

pytestmark = pytest.mark.skipif(
    INTERPRETER is None,
    reason="no interpreter with Bolo's helper packages (pyobjc) is available",
)

AX_GATE = pytest.mark.skipif(
    os.environ.get("BOLO_DAEMON_AX_TESTS") != "1",
    reason=(
        "mutates the frontmost app (real Cmd+V / selection change); "
        "set BOLO_DAEMON_AX_TESTS=1 to opt in"
    ),
)


class DaemonSession:
    """One spawned daemon plus line-level request/response helpers."""

    def __init__(self, parent_pid):
        self.process = subprocess.Popen(
            [INTERPRETER, str(DAEMON)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env={**os.environ, "BOLO_PARENT_PID": str(parent_pid)},
        )

    def write(self, raw_line):
        self.process.stdin.write(raw_line + "\n")
        self.process.stdin.flush()

    def request(self, payload, timeout=COLD_START_TIMEOUT):
        self.write(json.dumps(payload))
        return self.read_response(timeout)

    def read_response(self, timeout):
        """Read one response line, bounded so a wedged daemon fails fast."""
        import selectors

        deadline = time.monotonic() + timeout
        selector = selectors.DefaultSelector()
        selector.register(self.process.stdout, selectors.EVENT_READ)
        try:
            while True:
                remaining = deadline - time.monotonic()
                assert remaining > 0, "daemon produced no response within the timeout"
                if selector.select(remaining):
                    line = self.process.stdout.readline()
                    assert line.strip(), "daemon stdout closed before a response line"
                    return json.loads(line)
        finally:
            selector.close()

    def close(self):
        if self.process.poll() is None:
            try:
                self.write('{"type": "stop"}')
            except OSError:
                pass
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream is not None:
                stream.close()


@pytest.fixture
def daemon():
    session = DaemonSession(parent_pid=os.getpid())
    yield session
    session.close()


def test_ping_answers_pong_with_trust_state(daemon):
    reply = daemon.request({"type": "ping"})
    assert reply["type"] == "pong"
    assert isinstance(reply["trusted"], bool)


def test_trust_check_matches_per_call_script(daemon):
    script = subprocess.run(
        [INTERPRETER, str(REPO_ROOT / "accessibility_trusted.py")],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert script.returncode == 0
    reply = daemon.request({"type": "trust_check"})
    assert reply["type"] == "trust"
    assert reply["trusted"] == (script.stdout.strip() == "true")


def test_read_context_reports_context_shape(daemon):
    reply = daemon.request({"type": "read_context"})
    assert reply["type"] == "context"
    # "app" is a string on success (possibly empty) and null on a failed read.
    assert reply["app"] is None or isinstance(reply["app"], str)
    if reply["app"] is not None:
        for key in ("bundle_id", "before_cursor", "selected_text"):
            assert isinstance(reply[key], str)
        # The paste-target verdict rides along: False for a focused element
        # that is not editable (including password fields), null when no
        # element could be read (unknown, the runtime keeps pasting), and
        # never missing.
        assert "writable" in reply
        assert reply["writable"] is None or isinstance(reply["writable"], bool)
        before = reply["char_before_cursor"]
        assert before is None or isinstance(before, str)
        # Rust reads this as an unsigned integer; a bool or a float is dropped.
        assert type(reply["input_idle_ms"]) is int
        assert 0 <= reply["input_idle_ms"] < 2**64


def test_unknown_request_type_answers_error_and_continues(daemon):
    reply = daemon.request({"type": "bogus"})
    assert reply["type"] == "error"
    assert "bogus" in reply["message"]
    assert daemon.request({"type": "ping"})["type"] == "pong"


def test_malformed_lines_are_skipped_without_response(daemon):
    daemon.write("this is not json")
    daemon.write("")
    assert daemon.request({"type": "ping"})["type"] == "pong"


def test_stop_exits_zero(daemon):
    daemon.write('{"type": "stop"}')
    assert daemon.process.wait(timeout=5) == 0


def test_empty_paste_is_a_successful_no_op(daemon):
    reply = daemon.request({"type": "paste", "text": ""})
    assert reply == {"type": "paste_done", "ok": True}


def test_non_string_paste_payload_is_refused(daemon):
    reply = daemon.request({"type": "paste", "text": 7})
    assert reply == {"type": "paste_done", "ok": False}


def test_exits_when_parent_pid_is_dead():
    probe = subprocess.Popen(["/usr/bin/true"])
    dead_pid = probe.pid
    probe.wait()
    del probe
    session = DaemonSession(parent_pid=dead_pid)
    try:
        session.write('{"type": "ping"}')
        # The dead parent is detected when the request arrives: no response
        # line is written, the daemon just exits.
        assert session.process.wait(timeout=10) == 0
    finally:
        session.close()


# ---------------------------------------------------------------------------
# In-process paste tests over the mocked pasteboard from test_insert_text.
#
# The AX-gated tests below prove the real protocol against the real
# pasteboard; these drive the daemon's paste handler in-process with fakes,
# so ordinary test runs prove the reply/finalize split and the cancellation
# guard without posting a real Cmd+V into whatever app is focused.


def _in_process_daemon():
    """The daemon imported into this process; skips without local pyobjc."""
    sys.path.insert(0, str(REPO_ROOT))
    try:
        import accessibility_daemon
        import insert_text
    except Exception as error:
        pytest.skip(f"daemon cannot be imported in-process here: {error}")
    return accessibility_daemon, insert_text


def _fresh_daemon(monkeypatch):
    """In-process daemon modules plus a pristine PasteRestoreCoordinator.

    A fresh coordinator per test, counting from zero, keeps worker thread
    names and paste ids deterministic (bolo-paste-restore-1, -2, ...).
    """
    daemon_module, insert_module = _in_process_daemon()
    coordinator = daemon_module.PasteRestoreCoordinator()
    coordinator._generation = 0
    monkeypatch.setattr(daemon_module, "PASTE_RESTORE", coordinator)
    return daemon_module, insert_module


def _restore_workers():
    """Names of the daemon's paste-restore worker threads alive right now."""
    return {
        thread.name
        for thread in threading.enumerate()
        if thread.name.startswith("bolo-paste-restore-")
    }


def _wait_for_restore_worker(name, timeout=10):
    """True once the named paste-restore worker thread has finished."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        worker = next(
            (thread for thread in threading.enumerate() if thread.name == name),
            None,
        )
        if worker is None:
            return True
        worker.join(max(0.05, deadline - time.monotonic()))
        if not worker.is_alive():
            return True
    return name not in _restore_workers()


def test_paste_reply_is_sent_before_the_restore_window_closes(monkeypatch):
    """The reply must not wait out the read or the restore, and the background
    restore must never write to stdout, which is protocol-only."""
    from test_insert_text import install_mock_paste

    daemon_module, _insert = _fresh_daemon(monkeypatch)
    fake, _posted = install_mock_paste(
        monkeypatch, initial_text="user data", restore_timeout=1.0
    )
    stdout_probe = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stdout_probe)

    started = time.monotonic()
    reply = daemon_module.handle_paste({"type": "paste", "text": "dictated words"})
    elapsed = time.monotonic() - started

    assert reply == {"type": "paste_done", "ok": True, "paste_id": 1}
    assert elapsed < 0.5, (
        f"reply took {elapsed:.3f}s; the restore wait still blocks the reply"
    )
    fake.target_reads()
    assert fake.current_text() == "dictated words", "finalize should still be pending"
    assert daemon_module.handle_paste_result({"paste_id": 1})["outcome"] == "pending"

    assert _wait_for_restore_worker("bolo-paste-restore-1")
    assert fake.current_text() == "user data"
    assert daemon_module.handle_paste_result({"paste_id": 1})["outcome"] == "restored"
    assert stdout_probe.getvalue() == ""


def test_an_unread_paste_stays_on_the_clipboard_and_is_reported(monkeypatch):
    from test_insert_text import install_mock_paste

    daemon_module, insert_module = _fresh_daemon(monkeypatch)
    fake, _posted = install_mock_paste(
        monkeypatch, initial_text="user data", restore_timeout=0.05
    )
    monkeypatch.setattr(insert_module, "READ_TIMEOUT", 0.1)

    assert daemon_module.handle_paste({"text": "dictated words"})["ok"] is True
    assert _wait_for_restore_worker("bolo-paste-restore-1")
    assert daemon_module.handle_paste_result({"paste_id": 1})["outcome"] == "unread"
    assert fake.current_text() == "dictated words"


def test_a_kept_paste_stays_on_the_clipboard_once_it_was_read(monkeypatch):
    from test_insert_text import install_mock_paste

    daemon_module, _insert = _fresh_daemon(monkeypatch)
    fake, _posted = install_mock_paste(
        monkeypatch, initial_text="user data", restore_timeout=0.05
    )

    daemon_module.handle_paste({"text": " dictated words", "keep": True})
    fake.target_reads()
    assert fake.current_text() == " dictated words"
    assert _wait_for_restore_worker("bolo-paste-restore-1")
    assert daemon_module.handle_paste_result({"paste_id": 1})["outcome"] == "kept"
    assert fake.current_text() == "dictated words"


def test_a_copy_made_after_the_read_wins_over_a_kept_paste(monkeypatch):
    from test_insert_text import install_mock_paste

    daemon_module, _insert = _fresh_daemon(monkeypatch)
    fake, _posted = install_mock_paste(
        monkeypatch, initial_text="user data", restore_timeout=1.0
    )

    daemon_module.handle_paste({"text": "dictated words", "keep": True})
    fake.target_reads()
    fake.set_string_externally("copied by the user")
    assert _wait_for_restore_worker("bolo-paste-restore-1")
    assert fake.current_text() == "copied by the user"


def test_a_copy_made_while_waiting_wins_over_the_unread_paste(monkeypatch):
    from test_insert_text import install_mock_paste

    daemon_module, _insert = _fresh_daemon(monkeypatch)
    fake, _posted = install_mock_paste(monkeypatch, initial_text="user data")

    assert daemon_module.handle_paste({"text": "dictated words"})["ok"] is True
    fake.set_string_externally("copied by the user")
    assert _wait_for_restore_worker("bolo-paste-restore-1")
    assert daemon_module.handle_paste_result({"paste_id": 1})["outcome"] == "skipped"
    assert fake.current_text() == "copied by the user"


def test_a_paste_id_from_before_a_restart_never_matches_a_newer_paste(monkeypatch):
    from test_insert_text import install_mock_paste

    daemon_module, insert_module = _fresh_daemon(monkeypatch)
    fake, _posted = install_mock_paste(
        monkeypatch, initial_text="user data", restore_timeout=0.05
    )
    monkeypatch.setattr(insert_module, "READ_TIMEOUT", 0.1)

    def paste_after_start(pid):
        monkeypatch.setattr(daemon_module.os, "getpid", lambda: pid)
        coordinator = daemon_module.PasteRestoreCoordinator()
        monkeypatch.setattr(daemon_module, "PASTE_RESTORE", coordinator)
        paste_id = daemon_module.handle_paste({"text": "dictated"})["paste_id"]
        assert _wait_for_restore_worker(f"bolo-paste-restore-{paste_id}")
        return paste_id

    before = paste_after_start(4001)
    after = paste_after_start(4002)
    assert daemon_module.handle_paste_result({"paste_id": after})["outcome"] == "unread"
    assert daemon_module.handle_paste_result({"paste_id": before})["outcome"] == "skipped"


def test_two_quick_pastes_restore_the_clipboard_from_before_the_first(monkeypatch):
    """The newer paste wins, the stale finalize may not restore over it, and
    the first dictation never ends up as the user's clipboard."""
    from test_insert_text import install_mock_paste

    daemon_module, _insert = _fresh_daemon(monkeypatch)
    fake, _posted = install_mock_paste(
        monkeypatch, initial_text="user data", restore_timeout=0.05
    )

    generation_one, state_one = daemon_module.PASTE_RESTORE.begin("first")
    fake.target_reads()
    generation_two, state_two = daemon_module.PASTE_RESTORE.begin("second")
    fake.target_reads()

    assert daemon_module.PASTE_RESTORE.finalize(generation_one, state_one) == "skipped"
    assert fake.current_text() == "second"

    assert daemon_module.PASTE_RESTORE.finalize(generation_two, state_two) == "restored"
    assert fake.current_text() == "user data"


def test_another_process_can_read_the_paste_while_a_request_is_blocked(tmp_path):
    """End to end over a private pasteboard: the text is handed over from the
    main thread even though the request thread is stuck in a slow handler."""
    board = f"bolo-test-{os.getpid()}-{time.time_ns()}"
    script = tmp_path / "serve.py"
    script.write_text(
        f"""
import subprocess, sys, time
sys.path.insert(0, {str(REPO_ROOT)!r})
import accessibility_daemon as daemon, insert_text
from AppKit import NSPasteboard

class Board:
    @staticmethod
    def generalPasteboard():
        return NSPasteboard.pasteboardWithName_({board!r})

READER = '''
from AppKit import NSPasteboard
board = NSPasteboard.pasteboardWithName_({board!r})
print(board.stringForType_("public.utf8-plain-text"), file=__import__("sys").stderr)
'''
insert_text.NSPasteboard = Board
insert_text.post_cmd_v = lambda: None
Board.generalPasteboard().clearContents()
Board.generalPasteboard().setString_forType_("user data", "public.utf8-plain-text")

def slow(_request):
    subprocess.run([sys.executable, "-c", READER], timeout=5, check=True)
    time.sleep(1.0)
    subprocess.run([sys.executable, "-c", READER], timeout=5, check=True)
    return daemon.handle_paste_result({{"paste_id": (daemon.os.getpid() << 32) + 1}})

daemon.HANDLERS["read_context"] = slow
status = daemon.main()
Board.generalPasteboard().releaseGlobally()
raise SystemExit(status)
"""
    )
    requests = [{"type": "paste", "text": "dictated words"}, {"type": "read_context"}]
    result = subprocess.run(
        [INTERPRETER, str(script)],
        input="".join(json.dumps(request) + "\n" for request in requests),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    pasted, outcome = [json.loads(line) for line in result.stdout.splitlines()]
    assert pasted["ok"] is True
    assert outcome == {"type": "paste_result", "outcome": "restored"}
    lines = result.stderr.splitlines()
    assert lines.index("dictated words") < lines.index("user data")


def test_failed_pasteboard_write_replies_false_and_cancels_pending_finalize(
    monkeypatch,
):
    from test_insert_text import install_mock_paste

    daemon_module, _insert = _fresh_daemon(monkeypatch)
    fake, _posted = install_mock_paste(
        monkeypatch, initial_text="user data", restore_timeout=0.05
    )

    generation_one, state_one = daemon_module.PASTE_RESTORE.begin("first")
    workers_before = _restore_workers()
    fake.refuse_writes = True
    assert (
        daemon_module.handle_paste({"type": "paste", "text": "dictated"})
        == {"type": "paste_done", "ok": False}
    )
    # No finalize worker was spawned for the refused write...
    time.sleep(0.05)
    assert _restore_workers() == workers_before
    # ...and the failed begin cancelled the pending finalize for paste one.
    assert daemon_module.PASTE_RESTORE.finalize(generation_one, state_one) == "skipped"


@pytest.fixture
def kept_clipboard():
    """Put the user's clipboard back once the daemon is gone. An app that
    ignores the paste leaves the test text there."""
    insert_text = pytest.importorskip("insert_text")
    pasteboard = insert_text.NSPasteboard.generalPasteboard()
    snapshot = insert_text.snapshot_pasteboard(pasteboard)
    yield
    insert_text.restore_pasteboard(pasteboard, snapshot)


@AX_GATE
def test_paste_round_trip(kept_clipboard, daemon):
    reply = daemon.request({"type": "paste", "text": "bolo daemon ax test 9f8e7"})
    assert reply["type"] == "paste_done"
    assert reply["ok"] is True


@AX_GATE
def test_paste_reply_arrives_before_the_restore_window(monkeypatch, kept_clipboard):
    """Real-pasteboard proof that the restore wait is off the reply path.

    The restore window is stretched to 1s; the reply must land far sooner,
    which only holds when the finalize runs in the daemon's background.
    """
    monkeypatch.setenv("BOLO_INSERT_RESTORE_TIMEOUT", "1.0")
    session = DaemonSession(parent_pid=os.getpid())
    try:
        started = time.monotonic()
        reply = session.request(
            {"type": "paste", "text": "bolo daemon ax timing 8h7g6"}
        )
        elapsed = time.monotonic() - started
        assert reply["type"] == "paste_done"
        assert reply["ok"] is True
        assert elapsed < 0.5, (
            f"paste reply took {elapsed:.3f}s; the restore wait still blocks the reply"
        )
    finally:
        session.close()


@AX_GATE
def test_select_before_caret_refuses_a_target_that_is_not_there(daemon):
    reply = daemon.request({"type": "select_before_caret", "text": "zz-not-present-zz"})
    assert reply["type"] == "select_done"
    assert reply["selected"] is False


# ---------------------------------------------------------------------------
# Direct typing over the daemon protocol. In-process tests stub type_text,
# so no keystroke is posted into the focused app.


def test_type_request_replies_with_the_typing_outcome(monkeypatch):
    daemon_module, insert_module = _in_process_daemon()
    typed = []

    def fake_type_text(text):
        typed.append(text)
        return text != "refuse"

    monkeypatch.setattr(insert_module, "type_text", fake_type_text)
    assert daemon_module.HANDLERS["type"] is daemon_module.handle_type
    assert daemon_module.handle_type({"type": "type", "text": "hi\nthere"}) == {
        "type": "type_done",
        "ok": True,
    }
    assert daemon_module.handle_type({"type": "type", "text": "refuse"}) == {
        "type": "type_done",
        "ok": False,
    }
    assert typed == ["hi\nthere", "refuse"]


def test_non_string_type_payload_is_refused_without_typing(monkeypatch):
    daemon_module, insert_module = _in_process_daemon()
    monkeypatch.setattr(
        insert_module, "type_text", lambda _text: pytest.fail("must not type")
    )
    assert daemon_module.handle_type({"type": "type", "text": 7}) == {
        "type": "type_done",
        "ok": False,
    }


def test_empty_type_is_a_successful_no_op(daemon):
    # The real daemon process: an empty payload posts no event at all.
    reply = daemon.request({"type": "type", "text": ""})
    assert reply == {"type": "type_done", "ok": True}
