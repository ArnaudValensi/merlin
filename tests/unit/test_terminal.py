"""Tests for the terminal routes: the transcription API, its background
injection, the voice error broadcast and the cwd API."""

import asyncio
import json
import os
from unittest import mock

import pytest

from terminal import routes as tr


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _mock_auth(monkeypatch):
    """Mock auth module for consistent test credentials."""
    import auth

    monkeypatch.setattr(auth, "_get_password", lambda: "secret123")


# ---------------------------------------------------------------------------
# Transcription API
# ---------------------------------------------------------------------------


class TestTranscribeEndpoint:
    """POST /api/transcribe endpoint (fallback 200 path, no target)."""

    def _make_file(self, data=b"fake audio data", filename="recording.webm"):
        f = mock.AsyncMock()
        f.filename = filename
        f.read = mock.AsyncMock(return_value=data)
        return f

    def test_transcribe_returns_text(self):
        """Successful transcription returns JSON with text (fallback path)."""
        with (
            mock.patch("terminal.transcribe.transcribe", return_value="hello world"),
            mock.patch("os.unlink"),
        ):
            result = asyncio.run(
                tr.transcribe_audio(
                    file=self._make_file(),
                    language="en",
                    auto_enter="false",
                    target="",
                )
            )

        assert result.status_code == 200
        body = json.loads(result.body)
        assert body["text"] == "hello world"

    def test_transcribe_cleans_up_temp_file(self):
        """Temp file is deleted after transcription (fallback path)."""
        with (
            mock.patch("terminal.transcribe.transcribe", return_value="text"),
            mock.patch("os.unlink") as mock_unlink,
        ):
            asyncio.run(
                tr.transcribe_audio(
                    file=self._make_file(),
                    language="en",
                    auto_enter="false",
                    target="",
                )
            )

        mock_unlink.assert_called_once()

    def test_transcribe_error_returns_500(self):
        """Transcription failure returns 500 with error message."""
        with (
            mock.patch(
                "terminal.transcribe.transcribe",
                side_effect=RuntimeError("model failed"),
            ),
            mock.patch("os.unlink"),
        ):
            result = asyncio.run(
                tr.transcribe_audio(
                    file=self._make_file(),
                    language="en",
                    auto_enter="false",
                    target="",
                )
            )

        assert result.status_code == 500
        body = json.loads(result.body)
        assert "error" in body

    def test_subscription_required_returns_402(self):
        """A lapsed Merlin Cloud account is a final refusal, not a 500 the
        page would retry: 402 with the reason for the page to show."""
        from terminal.transcribe import SubscriptionRequired

        with (
            mock.patch(
                "terminal.transcribe.transcribe", side_effect=SubscriptionRequired()
            ),
            mock.patch("os.unlink"),
        ):
            result = asyncio.run(
                tr.transcribe_audio(
                    file=self._make_file(),
                    language="en",
                    auto_enter="false",
                    target="",
                )
            )

        assert result.status_code == 402
        assert "subscription" in json.loads(result.body)["error"]

    def test_unreadable_audio_returns_422(self):
        """Unreadable audio is final too: relayed as 422, not a retried 500."""
        from terminal.transcribe import AudioUnreadable

        with (
            mock.patch("terminal.transcribe.transcribe", side_effect=AudioUnreadable()),
            mock.patch("os.unlink"),
        ):
            result = asyncio.run(
                tr.transcribe_audio(
                    file=self._make_file(),
                    language="en",
                    auto_enter="false",
                    target="",
                )
            )

        assert result.status_code == 422
        assert "could not be processed" in json.loads(result.body)["error"]

    def test_transcribe_passes_language(self):
        """Language parameter is forwarded to transcribe()."""
        with (
            mock.patch(
                "terminal.transcribe.transcribe", return_value="bonjour"
            ) as mock_transcribe,
            mock.patch("os.unlink"),
        ):
            asyncio.run(
                tr.transcribe_audio(
                    file=self._make_file(),
                    language="fr",
                    auto_enter="false",
                    target="",
                )
            )

        assert mock_transcribe.call_args[0][1] == "fr"

    def test_transcribe_defaults_to_english(self):
        """Default language is English when explicitly passed."""
        with (
            mock.patch(
                "terminal.transcribe.transcribe", return_value="hello"
            ) as mock_transcribe,
            mock.patch("os.unlink"),
        ):
            asyncio.run(
                tr.transcribe_audio(
                    file=self._make_file(),
                    language="en",
                    auto_enter="false",
                    target="",
                )
            )

        assert mock_transcribe.call_args[0][1] == "en"

    def test_transcribe_rejects_invalid_language(self):
        """Invalid language falls back to English."""
        with (
            mock.patch(
                "terminal.transcribe.transcribe", return_value="hello"
            ) as mock_transcribe,
            mock.patch("os.unlink"),
        ):
            asyncio.run(
                tr.transcribe_audio(
                    file=self._make_file(),
                    language="xx",
                    auto_enter="false",
                    target="",
                )
            )

        assert mock_transcribe.call_args[0][1] == "en"


class TestTranscribeSizeLimit:
    """POST /api/transcribe rejects audio exceeding 100 MB."""

    def _make_file(self, data=b"fake audio data", filename="recording.webm"):
        f = mock.AsyncMock()
        f.filename = filename
        f.read = mock.AsyncMock(return_value=data)
        return f

    def test_rejects_oversized_audio(self):
        """Audio >25 MB returns 413."""
        big_data = b"x" * (25 * 1024 * 1024 + 1)
        result = asyncio.run(
            tr.transcribe_audio(
                file=self._make_file(data=big_data),
                language="en",
                auto_enter="false",
            )
        )
        assert result.status_code == 413
        body = json.loads(result.body)
        assert "too large" in body["error"].lower()

    def test_rejects_empty_audio_as_final(self):
        """Empty audio returns 422 (dropped by the page), never a retried 500."""
        with mock.patch("terminal.transcribe.transcribe") as mock_transcribe:
            result = asyncio.run(
                tr.transcribe_audio(
                    file=self._make_file(data=b""),
                    language="en",
                    auto_enter="false",
                    target="merlin:@1",
                )
            )
        assert result.status_code == 422
        assert "empty" in json.loads(result.body)["error"]
        mock_transcribe.assert_not_called()

    def test_accepts_exact_limit(self):
        """Audio exactly 25 MB is accepted."""
        data = b"x" * (25 * 1024 * 1024)
        with (
            mock.patch("terminal.transcribe.transcribe", return_value="ok"),
            mock.patch("os.unlink"),
        ):
            result = asyncio.run(
                tr.transcribe_audio(
                    file=self._make_file(data=data),
                    language="en",
                    auto_enter="false",
                    target="",
                )
            )
        assert result.status_code == 200


class TestTranscribeServerSideInjection:
    """POST /api/transcribe with a valid target (202 path) and the fallback."""

    def _make_file(self, data=b"fake audio", filename="recording.webm"):
        f = mock.AsyncMock()
        f.filename = filename
        f.read = mock.AsyncMock(return_value=data)
        return f

    async def _drain(self):
        tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def test_valid_target_returns_202_and_schedules(self):
        """A valid target answers 202 and schedules the injection with that
        exact target, language and auto_enter, on the saved audio file."""
        captured = {}

        async def fake_inject(tmp_path, language, target, auto_enter):
            captured["args"] = (language, target, auto_enter)
            captured["existed"] = os.path.exists(tmp_path)
            os.unlink(tmp_path)

        async def run():
            with mock.patch(
                "terminal.routes._transcribe_and_inject", side_effect=fake_inject
            ):
                result = await tr.transcribe_audio(
                    file=self._make_file(),
                    language="fr",
                    auto_enter="true",
                    target="merlin:@12",
                )
                await self._drain()
                return result

        result = asyncio.run(run())
        assert result.status_code == 202
        assert json.loads(result.body)["status"] == "accepted"
        assert captured["args"] == ("fr", "merlin:@12", True)
        assert captured["existed"] is True

    @pytest.mark.parametrize(
        "bad",
        [
            "",
            "merlin",
            "merlin:12",
            "mer lin:@1",
            ":@1",
            # Surrounding whitespace must NOT be normalised into a match: the
            # value is taken verbatim, so these fall back rather than being
            # trimmed to merlin:@12 and injected somewhere the page did not name.
            " merlin:@12",
            "merlin:@12 ",
            "merlin:@12\n",
            "\tmerlin:@12",
        ],
    )
    def test_missing_or_malformed_target_falls_back(self, bad):
        """No target, or one that is not exactly session:@id, takes the 200 path
        and schedules no injection."""
        with (
            mock.patch("terminal.transcribe.transcribe", return_value="hello"),
            mock.patch("os.unlink"),
            mock.patch("terminal.routes._transcribe_and_inject") as inject,
        ):
            result = asyncio.run(
                tr.transcribe_audio(
                    file=self._make_file(),
                    language="en",
                    auto_enter="false",
                    target=bad,
                )
            )
        assert result.status_code == 200
        assert json.loads(result.body)["text"] == "hello"
        inject.assert_not_called()

    @pytest.mark.parametrize(
        "good", ["merlin:@12", "my-proj:@3", "proj_x:@10", "projé:@1"]
    )
    def test_accepted_target_shapes_schedule_injection(self, good):
        """Real session names (hyphen, underscore, Unicode) with a window id
        answer 202 and schedule with the exact value, unchanged."""
        captured = {}

        async def fake_inject(tmp_path, language, target, auto_enter):
            captured["target"] = target
            os.unlink(tmp_path)

        async def run():
            with mock.patch(
                "terminal.routes._transcribe_and_inject", side_effect=fake_inject
            ):
                result = await tr.transcribe_audio(
                    file=self._make_file(),
                    language="en",
                    auto_enter="false",
                    target=good,
                )
                await self._drain()
                return result

        result = asyncio.run(run())
        assert result.status_code == 202
        assert captured["target"] == good


class TestTranscribeAndInject:
    """_transcribe_and_inject drives board.sweep to reach the target window,
    with the tmux helpers patched (their argv is checked in test_board_sweep)."""

    def _run(
        self,
        *,
        text="hello",
        target="merlin:@12",
        auto_enter=False,
        send_ok=True,
        enter_ok=True,
        transcribe_exc=None,
    ):
        if transcribe_exc is not None:
            cm_transcribe = mock.patch(
                "terminal.transcribe.transcribe", side_effect=transcribe_exc
            )
        else:
            cm_transcribe = mock.patch(
                "terminal.transcribe.transcribe", return_value=text
            )
        # One parent records the order of the tmux steps across all three helpers.
        parent = mock.Mock()
        parent.exit_cm.return_value = None
        parent.send_lit.return_value = send_ok
        parent.send_enter.return_value = enter_ok
        with (
            cm_transcribe,
            mock.patch(
                "terminal.routes._broadcast_voice_error", mock.AsyncMock()
            ) as broadcast,
            mock.patch("board.sweep.exit_copy_mode", parent.exit_cm),
            mock.patch("board.sweep.send_literal", parent.send_lit),
            mock.patch("board.sweep.send_enter", parent.send_enter),
            mock.patch("terminal.routes._unlink_safe") as unlink,
            mock.patch.object(tr.logger, "warning") as warn,
        ):
            asyncio.run(
                tr._transcribe_and_inject("/tmp/audio.webm", "en", target, auto_enter)
            )
        return {
            "exit_cm": parent.exit_cm,
            "send_lit": parent.send_lit,
            "send_enter": parent.send_enter,
            "order": [c[0] for c in parent.mock_calls],
            "unlink": unlink,
            "warn": warn,
            "broadcast": broadcast,
        }

    def test_sends_text_to_target_window(self):
        r = self._run(text="git status", target="merlin:@7")
        r["exit_cm"].assert_called_once_with("merlin:@7")
        r["send_lit"].assert_called_once_with("merlin:@7", "git status")
        r["send_enter"].assert_not_called()
        r["warn"].assert_not_called()
        r["unlink"].assert_called_once_with("/tmp/audio.webm")
        # Copy-mode is left before the text is sent.
        assert r["order"] == ["exit_cm", "send_lit"]

    def test_auto_enter_sends_enter_after_text(self):
        r = self._run(text="ls", auto_enter=True)
        r["send_lit"].assert_called_once_with("merlin:@12", "ls")
        r["send_enter"].assert_called_once_with("merlin:@12")
        r["warn"].assert_not_called()
        # Exact order: leave copy-mode, send the text, then the standalone Enter
        # (after the gap, which the code sleeps between send_lit and send_enter).
        assert r["order"] == ["exit_cm", "send_lit", "send_enter"]

    def test_failed_send_logs_and_skips_enter(self):
        r = self._run(auto_enter=True, send_ok=False)
        r["send_lit"].assert_called_once()
        r["send_enter"].assert_not_called()
        r["warn"].assert_called_once()
        r["unlink"].assert_called_once_with("/tmp/audio.webm")

    def test_failed_enter_is_logged(self):
        """The text landed but the standalone Enter failed (window vanished in
        the gap): warn, do not retry, still clean up."""
        r = self._run(text="deploy", auto_enter=True, send_ok=True, enter_ok=False)
        r["send_lit"].assert_called_once_with("merlin:@12", "deploy")
        r["send_enter"].assert_called_once_with("merlin:@12")
        r["warn"].assert_called_once()
        # The warning names the target and the text length.
        args = r["warn"].call_args[0]
        assert "merlin:@12" in args
        assert len("deploy") in args
        r["unlink"].assert_called_once_with("/tmp/audio.webm")

    def test_empty_transcription_writes_nothing(self):
        r = self._run(text="", auto_enter=True)
        r["exit_cm"].assert_not_called()
        r["send_lit"].assert_not_called()
        r["send_enter"].assert_not_called()
        r["unlink"].assert_called_once_with("/tmp/audio.webm")

    def test_temp_file_cleaned_on_transcribe_error(self):
        r = self._run(transcribe_exc=RuntimeError("boom"))
        r["send_lit"].assert_not_called()
        r["unlink"].assert_called_once_with("/tmp/audio.webm")

    def test_transcribe_error_is_broadcast_to_pages(self):
        """The page got a 202, so a later failure must reach it another way."""
        r = self._run(transcribe_exc=RuntimeError("boom"))
        r["broadcast"].assert_awaited_once()

    def test_subscription_refusal_is_broadcast_with_its_reason(self):
        from terminal.transcribe import SubscriptionRequired

        r = self._run(transcribe_exc=SubscriptionRequired())
        r["send_lit"].assert_not_called()
        (message,) = r["broadcast"].await_args.args
        assert "subscription" in message
        r["unlink"].assert_called_once_with("/tmp/audio.webm")

    def test_success_broadcasts_nothing(self):
        r = self._run(text="ls")
        r["broadcast"].assert_not_awaited()


class TestBroadcastVoiceError:
    """_broadcast_voice_error sends one control frame to every connected page.

    Delivery runs in each page's own sender task (see broadcast_control), so
    the test lets those tasks run before looking."""

    def test_sends_frame_to_every_page_and_survives_a_dead_socket(self):
        live = tr.SessionReportState()
        live.websocket = mock.AsyncMock()
        dead = tr.SessionReportState()
        dead_socket = mock.AsyncMock()
        dead_socket.send_text.side_effect = RuntimeError("closed")
        dead.websocket = dead_socket
        unbound = tr.SessionReportState()

        async def go():
            await tr._broadcast_voice_error("no sub")
            await asyncio.sleep(0.05)

        with mock.patch.object(tr, "_client_views", {dead, live, unbound}):
            asyncio.run(go())

        frame = live.websocket.send_text.await_args.args[0]
        assert frame.startswith("\x00")
        assert json.loads(frame[1:]) == {"type": "voice_error", "message": "no sub"}
        dead_socket.send_text.assert_awaited_once()
        # The failing page is dropped and closed so it reconnects.
        assert dead.websocket is None
        dead_socket.close.assert_awaited_once()


# ---------------------------------------------------------------------------
# Mic trace
# ---------------------------------------------------------------------------


class TestMicTrace:
    """POST /api/terminal/mic-trace: one line in merlin.log per mic request."""

    def _request(self, ua="Mozilla/5.0 (iPhone; CPU iPhone OS 26_6_1)"):
        req = mock.Mock()
        req.headers = {"user-agent": ua}
        return req

    def _logged(self, caplog, trace, ua=None):
        req = self._request() if ua is None else self._request(ua)
        with caplog.at_level("INFO", logger="merlin.terminal"):
            result = asyncio.run(tr.mic_trace(trace, req))
        assert result.status_code == 200
        (rec,) = [r for r in caplog.records if r.getMessage().startswith("mic-trace")]
        return rec

    def test_a_refusal_is_a_warning_with_the_whole_trace(self, caplog):
        trace = tr.MicTrace(
            outcome="NotAllowedError",
            message="The request is not allowed",
            ms=4,
            seq=3,
            denials_before=0,
            permission="prompt",
            field_focused=True,
            last_away_s=312.5,
        )
        rec = self._logged(caplog, trace)
        assert rec.levelname == "WARNING"
        kind, _, payload = rec.getMessage().partition(" {")
        assert kind == "mic-trace denied"
        data = json.loads("{" + payload)
        assert data["outcome"] == "NotAllowedError"
        assert data["ms"] == 4
        assert data["denials_before"] == 0
        assert data["field_focused"] is True
        assert data["last_away_s"] == 312.5
        assert "iPhone OS 26_6_1" in data["ua"]

    def test_a_grant_is_info(self, caplog):
        rec = self._logged(caplog, tr.MicTrace(outcome="granted", ms=900))
        assert rec.levelname == "INFO"
        assert rec.getMessage().startswith("mic-trace granted {")

    def test_the_user_agent_is_bounded(self, caplog):
        rec = self._logged(caplog, tr.MicTrace(outcome="granted"), ua="x" * 1000)
        data = json.loads(rec.getMessage().partition(" ")[2].partition(" ")[2])
        assert data["ua"] == "x" * 200

    def test_unknown_keys_are_dropped_and_long_values_refused(self):
        trace = tr.MicTrace.model_validate({"outcome": "granted", "secret": "nope"})
        assert "secret" not in trace.model_dump()
        with pytest.raises(ValueError):
            tr.MicTrace(outcome="x" * 41)
        with pytest.raises(ValueError):
            tr.MicTrace(outcome="granted", message="m" * 301)


# ---------------------------------------------------------------------------
# Terminal CWD API
# ---------------------------------------------------------------------------


class TestTerminalCwd:
    """GET /api/terminal/cwd endpoint."""

    def test_returns_cwd_in_git_repo(self):
        """Returns CWD with is_git_repo=True when in a git repo."""

        async def run():
            with mock.patch("asyncio.create_subprocess_exec") as mock_exec:
                # First call: tmux display-message
                tmux_proc = mock.AsyncMock()
                tmux_proc.communicate.return_value = (b"/home/user/project\n", b"")
                tmux_proc.returncode = 0
                # Second call: git rev-parse
                git_proc = mock.AsyncMock()
                git_proc.communicate.return_value = (b"/home/user/project\n", b"")
                git_proc.returncode = 0
                mock_exec.side_effect = [tmux_proc, git_proc]

                result = await tr.api_terminal_cwd()

            body = json.loads(result.body)
            assert body["cwd"] == "/home/user/project"
            assert body["is_git_repo"] is True
            assert body["repo_root"] == "/home/user/project"

        asyncio.run(run())

    def test_returns_null_when_tmux_fails(self):
        """Returns null CWD when tmux is not running."""

        async def run():
            with mock.patch("asyncio.create_subprocess_exec") as mock_exec:
                proc = mock.AsyncMock()
                proc.communicate.return_value = (b"", b"no server running")
                proc.returncode = 1
                mock_exec.return_value = proc

                result = await tr.api_terminal_cwd()

            body = json.loads(result.body)
            assert body["cwd"] is None
            assert body["is_git_repo"] is False

        asyncio.run(run())

    def test_returns_not_git_repo(self):
        """Returns is_git_repo=False when CWD is not in a git repo."""

        async def run():
            with mock.patch("asyncio.create_subprocess_exec") as mock_exec:
                tmux_proc = mock.AsyncMock()
                tmux_proc.communicate.return_value = (b"/tmp\n", b"")
                tmux_proc.returncode = 0
                git_proc = mock.AsyncMock()
                git_proc.communicate.return_value = (b"", b"fatal: not a git repo")
                git_proc.returncode = 128
                mock_exec.side_effect = [tmux_proc, git_proc]

                result = await tr.api_terminal_cwd()

            body = json.loads(result.body)
            assert body["cwd"] == "/tmp"
            assert body["is_git_repo"] is False
            assert body["repo_root"] is None

        asyncio.run(run())


# ---------------------------------------------------------------------------
# Clipboard sync
# ---------------------------------------------------------------------------


class TestClipboardSync:
    """_sync_clipboard writes text to /tmp/merlin-clipboard/current.txt."""

    @pytest.fixture(autouse=True)
    def _setup_clipboard_dir(self, tmp_path, monkeypatch):
        """Redirect CLIPBOARD_DIR to tmp for isolation."""
        monkeypatch.setattr(tr, "CLIPBOARD_DIR", tmp_path / "clipboard")
        self.clip_dir = tmp_path / "clipboard"

    def test_writes_text_to_file(self):
        tr._sync_clipboard("hello world")
        assert (self.clip_dir / "current.txt").read_text() == "hello world"

    def test_creates_directory(self):
        assert not self.clip_dir.exists()
        tr._sync_clipboard("test")
        assert self.clip_dir.exists()

    def test_overwrites_previous(self):
        tr._sync_clipboard("first")
        tr._sync_clipboard("second")
        assert (self.clip_dir / "current.txt").read_text() == "second"

    def test_empty_text(self):
        tr._sync_clipboard("")
        assert (self.clip_dir / "current.txt").read_text() == ""

    def test_unicode_text(self):
        text = "Hello \u4e16\u754c \U0001f680 caf\u00e9"
        tr._sync_clipboard(text)
        assert (self.clip_dir / "current.txt").read_text() == text

    def test_large_text(self):
        text = "x" * (1024 * 1024)  # 1MB
        tr._sync_clipboard(text)
        assert (self.clip_dir / "current.txt").read_text() == text

    def test_atomic_write_no_partial(self):
        """Temp file should not linger after successful write."""
        tr._sync_clipboard("data")
        assert not (self.clip_dir / ".current.tmp").exists()
        assert (self.clip_dir / "current.txt").exists()


class TestSafeBasename:
    """_safe_basename sanitizes filenames for shell-safe path injection."""

    def test_keeps_simple_name(self):
        assert tr._safe_basename("report.pdf") == "report.pdf"

    def test_strips_path_components(self):
        assert tr._safe_basename("/etc/passwd") == "passwd"
        assert tr._safe_basename("../../etc/passwd") == "passwd"

    def test_replaces_whitespace(self):
        assert tr._safe_basename("my file.txt") == "my_file.txt"

    def test_replaces_shell_metacharacters(self):
        assert tr._safe_basename("a;b&c|d.txt") == "a_b_c_d.txt"
        assert tr._safe_basename("$(rm).sh") == "__rm_.sh"

    def test_strips_leading_dots(self):
        assert tr._safe_basename(".bashrc") == "bashrc"

    def test_caps_length(self):
        long = "a" * 200 + ".txt"
        out = tr._safe_basename(long)
        assert len(out) <= 80
        assert out.endswith(".txt")

    def test_empty_falls_back_to_file(self):
        assert tr._safe_basename("") == "file"
        assert tr._safe_basename(None) == "file"
        assert tr._safe_basename("///") == "file"
