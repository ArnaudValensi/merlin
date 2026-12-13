"""Tests for the tmux sweep parser (board/sweep.py). Pure string parsing."""

import subprocess

import pytest

from board import sweep


def line(**over):
    fields = {
        "@agent_sid": "s1",
        "@agent_state": "busy",
        "@agent_cwd": "/home/u/proj",
        "@agent_parent": "",
        "@agent_relation": "",
        "session_name": "t",
        "window_id": "@1",
        "window_index": "1",
        "window_active": "0",
        "window_activity": "1700",
        "window_name": "claude",
        "@job_id": "",
        "@job_report": "",
        "@job_exit": "",
        "@job_finished": "",
    }
    fields.update(over)
    return "\t".join(str(fields[f]) for f in sweep._FIELDS)


def sline(**over):
    fields = {
        "session_name": "alpha",
        "session_id": "$1",
        "session_created": "1699999900",
        "session_attached": "1",
        "session_windows": "3",
        "session_activity": "1700",
    }
    fields.update(over)
    return "\t".join(str(fields[f]) for f in sweep._SESSION_FIELDS)


class TestParseSweep:
    def test_parses_a_full_row(self):
        (w,) = sweep.parse_sweep(line())
        assert w.sid == "s1"
        assert w.state == "busy"
        assert w.cwd == "/home/u/proj"
        assert w.window_id == "@1"
        assert w.index == 1
        assert w.activity == 1700
        assert w.is_agent is True

    def test_window_index_parsed(self):
        (w,) = sweep.parse_sweep(line(window_index="7"))
        assert w.index == 7

    def test_non_numeric_index_defaults_zero(self):
        (w,) = sweep.parse_sweep(line(window_index="x"))
        assert w.index == 0

    def test_active_flag(self):
        (w,) = sweep.parse_sweep(line(window_active="1"))
        assert w.active is True

    def test_plain_window_is_not_an_agent(self):
        (w,) = sweep.parse_sweep(line(**{"@agent_state": ""}))
        assert w.is_agent is False
        assert w.state == ""

    def test_state_is_lowercased_and_trimmed(self):
        (w,) = sweep.parse_sweep(line(**{"@agent_state": " DONE "}))
        assert w.state == "done"

    def test_relation_is_lowercased(self):
        (w,) = sweep.parse_sweep(line(**{"@agent_relation": "Sibling"}))
        assert w.relation == "sibling"

    def test_multiple_rows(self):
        raw = line(**{"@agent_sid": "a"}) + "\n" + line(**{"@agent_sid": "b"})
        assert [w.sid for w in sweep.parse_sweep(raw)] == ["a", "b"]

    def test_blank_lines_skipped(self):
        raw = "\n" + line() + "\n\n"
        assert len(sweep.parse_sweep(raw)) == 1

    def test_wrong_field_count_skipped(self):
        assert sweep.parse_sweep("too\tfew\tfields") == []

    def test_non_numeric_activity_defaults_zero(self):
        (w,) = sweep.parse_sweep(line(window_activity=""))
        assert w.activity == 0

    def test_window_name_with_spaces_survives(self):
        (w,) = sweep.parse_sweep(line(window_name="my long name"))
        assert w.name == "my long name"

    def test_empty_input(self):
        assert sweep.parse_sweep("") == []


class TestParseSessions:
    def test_parses_a_session_row(self):
        (s,) = sweep.parse_sessions(sline())
        assert s.name == "alpha"
        assert s.session_id == "$1"
        assert s.created == 1699999900
        assert s.attached is True
        assert s.windows == 3
        assert s.activity == 1700

    def test_detached_session(self):
        (s,) = sweep.parse_sessions(sline(session_attached="0"))
        assert s.attached is False

    def test_multiple_sessions(self):
        raw = sline(session_name="a") + "\n" + sline(session_name="b")
        assert [s.name for s in sweep.parse_sessions(raw)] == ["a", "b"]

    def test_wrong_field_count_skipped(self):
        assert sweep.parse_sessions("only\ttwo") == []

    def test_name_with_spaces_survives(self):
        (s,) = sweep.parse_sessions(sline(session_name="my project"))
        assert s.name == "my project"

    def test_empty_input(self):
        assert sweep.parse_sessions("") == []


class TestSanitizeSessionName:
    def test_dots_and_colons_become_underscores(self):
        assert sweep.sanitize_session_name("v1.2:beta") == "v1_2_beta"

    def test_trims_whitespace(self):
        assert sweep.sanitize_session_name("  proj  ") == "proj"

    def test_empty_falls_back(self):
        assert sweep.sanitize_session_name("") == "session"
        assert sweep.sanitize_session_name("  ") == "session"


@pytest.mark.parametrize(
    "target,valid",
    [
        ("merlin:@12", True),
        ("my-proj_x:@3", True),
        ("projé:@1", True),
        # tmux keeps the spaces of a session name, its edges included.
        ("music lessons:@381", True),
        (" lead trail :@3", True),
        (" :@2", True),
        ("", False),
        ("merlin", False),
        ("merlin:12", False),
        ("merlin:@", False),
        (":@1", False),
        ("a:b:@1", False),
        # Nothing around the window id, and only ASCII digits in it.
        ("merlin:@12 ", False),
        ("merlin: @12", False),
        ("merlin:@ 12", False),
        ("merlin:@12\n", False),
        ("merlin:@١٢", False),
        # Control characters, which tmux refuses in a session name.
        ("\tmerlin:@12", False),
        ("mer\nlin:@12", False),
        ("mer\0lin:@12", False),
        ("mer\x7flin:@12", False),
    ],
)
def test_valid_target(target, valid):
    assert sweep.valid_target(target) is valid


class TestCheckedSweep:
    def test_missing_tmux_is_unknown_but_board_remains_empty(self, monkeypatch):
        monkeypatch.setattr(sweep.shutil, "which", lambda _name: None)

        assert sweep.run_sweep_checked() is None
        assert sweep.run_sweep() == []

    def test_failed_tmux_is_unknown(self, monkeypatch):
        monkeypatch.setattr(sweep.shutil, "which", lambda _name: "/usr/bin/tmux")
        monkeypatch.setattr(
            sweep.subprocess,
            "run",
            lambda *args, **kwargs: subprocess.CompletedProcess(
                args, 1, "", "no server"
            ),
        )

        assert sweep.run_sweep_checked() is None

    def test_successful_empty_tmux_is_known_empty(self, monkeypatch):
        monkeypatch.setattr(sweep.shutil, "which", lambda _name: "/usr/bin/tmux")
        monkeypatch.setattr(
            sweep.subprocess,
            "run",
            lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "", ""),
        )

        assert sweep.run_sweep_checked() == []


class TestClientSessionInfo:
    def test_parses_session_and_active_window(self, monkeypatch):
        monkeypatch.setattr(
            sweep,
            "_tmux_capture",
            lambda _args: "renamed\t$4\t1699999900\t@7\t2\tapi\n",
        )

        assert sweep.client_session_info("/dev/pts/9") == sweep.ClientSession(
            name="renamed",
            session_id="$4",
            created=1699999900,
            window_id="@7",
            window_index=2,
            window_name="api",
        )

    def test_rejects_malformed_or_missing_client(self, monkeypatch):
        monkeypatch.setattr(sweep, "_tmux_capture", lambda _args: "incomplete\t$4")
        assert sweep.client_session_info("/dev/pts/9") is None
        assert sweep.client_session_info("") is None


class TestCheckedSessionSweep:
    def test_missing_tmux_is_unknown(self, monkeypatch):
        monkeypatch.setattr(sweep.shutil, "which", lambda _name: None)

        assert sweep.run_session_sweep_checked() is None

    def test_transient_tmux_failure_is_unknown(self, monkeypatch):
        monkeypatch.setattr(sweep.shutil, "which", lambda _name: "/usr/bin/tmux")
        monkeypatch.setattr(
            sweep.subprocess,
            "run",
            lambda *args, **kwargs: subprocess.CompletedProcess(
                args, 1, "", "temporary server error"
            ),
        )

        assert sweep.run_session_sweep_checked() is None

    def test_no_server_is_known_empty(self, monkeypatch):
        monkeypatch.setattr(sweep.shutil, "which", lambda _name: "/usr/bin/tmux")
        monkeypatch.setattr(
            sweep.subprocess,
            "run",
            lambda *args, **kwargs: subprocess.CompletedProcess(
                args, 1, "", "no server running on /tmp/tmux-1000/default"
            ),
        )

        assert sweep.run_session_sweep_checked() == []

    def test_success_parses_sessions(self, monkeypatch):
        monkeypatch.setattr(sweep.shutil, "which", lambda _name: "/usr/bin/tmux")
        monkeypatch.setattr(
            sweep.subprocess,
            "run",
            lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, sline(), ""),
        )

        assert sweep.run_session_sweep_checked() == sweep.parse_sessions(sline())


class TestInjectionHelpers:
    """send_literal / send_enter build the exact tmux argv and stay best-effort."""

    def _patch_run(self, monkeypatch, rc=0, exc=None):
        calls = []

        def fake_run(cmd, *a, **kw):
            calls.append(cmd)
            if exc is not None:
                raise exc
            return subprocess.CompletedProcess(cmd, rc, "", "")

        monkeypatch.setattr(sweep.shutil, "which", lambda _name: "/usr/bin/tmux")
        monkeypatch.setattr(sweep.subprocess, "run", fake_run)
        return calls

    def test_send_literal_argv(self, monkeypatch):
        # A transcription that starts with a dash must survive the -- guard.
        calls = self._patch_run(monkeypatch)
        assert sweep.send_literal("merlin:@12", "-rf everything") is True
        assert calls == [
            ["tmux", "send-keys", "-t", "merlin:@12", "-l", "--", "-rf everything"]
        ]

    def test_send_enter_argv(self, monkeypatch):
        calls = self._patch_run(monkeypatch)
        assert sweep.send_enter("merlin:@12") is True
        assert calls == [["tmux", "send-keys", "-t", "merlin:@12", "Enter"]]

    def test_false_on_nonzero_exit(self, monkeypatch):
        self._patch_run(monkeypatch, rc=1)
        assert sweep.send_literal("merlin:@12", "hi") is False
        assert sweep.send_enter("merlin:@12") is False

    def test_false_on_timeout(self, monkeypatch):
        self._patch_run(monkeypatch, exc=subprocess.TimeoutExpired(["tmux"], 5))
        assert sweep.send_literal("merlin:@12", "hi") is False
        assert sweep.send_enter("merlin:@12") is False

    def test_false_without_tmux(self, monkeypatch):
        monkeypatch.setattr(sweep.shutil, "which", lambda _name: None)
        assert sweep.send_literal("merlin:@12", "hi") is False
        assert sweep.send_enter("merlin:@12") is False

    def test_false_without_target(self, monkeypatch):
        monkeypatch.setattr(sweep.shutil, "which", lambda _name: "/usr/bin/tmux")
        assert sweep.send_literal("", "hi") is False
        assert sweep.send_enter("") is False


class TestExitCopyModeTarget:
    """exit_copy_mode reads the target's active pane and cancels its mode."""

    def test_cancels_on_a_window_target(self, monkeypatch):
        seen = {}

        def fake_capture(args):
            seen["cap"] = args
            return "1\t%3\n"

        def fake_run_ok(args):
            seen["run"] = args
            return True

        monkeypatch.setattr(sweep, "_tmux_capture", fake_capture)
        monkeypatch.setattr(sweep, "_run_ok", fake_run_ok)
        assert sweep.exit_copy_mode("merlin:@12") is True
        assert seen["cap"] == [
            "display-message",
            "-p",
            "-t",
            "merlin:@12",
            "#{pane_in_mode}\t#{pane_id}",
        ]
        assert seen["run"] == ["send-keys", "-t", "%3", "-X", "cancel"]

    def test_noop_when_not_in_mode(self, monkeypatch):
        called = []
        monkeypatch.setattr(sweep, "_tmux_capture", lambda args: "0\t%3\n")
        monkeypatch.setattr(sweep, "_run_ok", lambda args: called.append(args) or True)
        assert sweep.exit_copy_mode("merlin:@12") is False
        assert called == []

    def test_false_on_empty_target(self):
        assert sweep.exit_copy_mode("") is False
