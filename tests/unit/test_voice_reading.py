"""Reading the last answer aloud, the server side: the last answer taken from
the tail of a transcript (``transcript.last_answer``), ``voice/reading.py`` and
its three routes. Transcripts are written by hand, the window is a stub that
records every write, and the voice server is a function: nothing is sent."""

import asyncio
import json
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from board import sweep
from lib import skills
from voice import reading, routes, session, speech, transcript, tts
from voice.transcript import last_answer


def _line(**fields) -> str:
    return json.dumps(fields) + "\n"


_ids = iter(range(10**9))


def user(content, **extra):
    return _line(
        type="user", uuid=f"u{next(_ids)}", message={"content": content}, **extra
    )


def text(value, **extra):
    block = {"type": "text", "text": value}
    return _line(
        type="assistant", uuid=f"a{next(_ids)}", message={"content": [block]}, **extra
    )


def tool(name="Bash", **extra):
    block = {"type": "tool_use", "id": f"t{next(_ids)}", "name": name}
    return _line(
        type="assistant", uuid=f"a{next(_ids)}", message={"content": [block]}, **extra
    )


def result(content="ok"):
    return user([{"type": "tool_result", "tool_use_id": "t", "content": content}])


END = _line(type="system", subtype="turn_duration", durationMs=10)
NOTIFICATION = user("<task-notification>done</task-notification>")


@pytest.fixture
def path(tmp_path):
    return tmp_path / "conv.jsonl"


# ---------------------------------------------------------------------------
# The last answer
# ---------------------------------------------------------------------------


def turns(n=1) -> list[str]:
    """``n`` finished turns, every line with its own id, as Claude writes."""
    lines = []
    for _ in range(n):
        lines += [user("q"), text("Looking at X."), tool(), result()]
        lines += [text("Done."), END]
    return lines


TURN = turns()


@pytest.mark.parametrize(
    ("lines", "busy", "expected"),
    [
        pytest.param(TURN, False, ["Done."], id="finished turn with tools"),
        pytest.param(
            [user("q"), tool(), result(), text("One."), text("Two."), END],
            False,
            ["One.", "Two."],
            id="several blocks",
        ),
        pytest.param(
            [*TURN, user("next"), text("A remark."), tool()],
            True,
            ["Done."],
            id="busy with a previous answer",
        ),
        pytest.param(
            [user("q"), text("A remark."), tool()], True, [], id="busy, first turn"
        ),
        pytest.param([text("A remark.")], True, [], id="busy, no boundary at all"),
        pytest.param(
            [*TURN, NOTIFICATION, text("The task ended."), tool()],
            True,
            ["Done."],
            id="busy on a background notification",
        ),
        pytest.param(
            [*TURN, NOTIFICATION, text("All good."), END],
            False,
            ["All good."],
            id="after a background notification",
        ),
        pytest.param(TURN, True, ["Done."], id="still busy as the turn ends"),
        pytest.param(
            [*TURN, user("q2"), text("May I run it?"), tool()],
            False,
            ["May I run it?"],
            id="ask",
        ),
        pytest.param(
            [
                *TURN,
                user("q2"),
                text("I start."),
                tool(),
                user([{"type": "text", "text": "[Request interrupted by user]"}]),
            ],
            False,
            ["I start."],
            id="interrupted",
        ),
        pytest.param(
            [*TURN, user("q2"), text("I start."), tool(), user("q3"), text("Hm.")],
            True,
            ["I start."],
            id="busy after an interrupted turn",
        ),
        pytest.param(
            [
                user("q"),
                text("One."),
                text("from a subagent", isSidechain=True),
                tool(isSidechain=True),
                text("Two."),
                text("from a subagent", isSidechain=True),
            ],
            False,
            ["One.", "Two."],
            id="sidechain lines",
        ),
        pytest.param([], False, [], id="empty"),
        pytest.param([user("q")], False, [], id="a prompt only"),
        pytest.param(
            [*TURN, '{"type": "assistant", "mess'],
            False,
            ["Done."],
            id="partial last line",
        ),
    ],
)
def test_the_last_answer(path, lines, busy, expected):
    path.write_text("".join(lines))
    assert last_answer("claude", path, busy) == expected


def test_a_missing_transcript_has_no_answer(path):
    assert last_answer("claude", path) == []


def test_another_provider_goes_through_the_same_seam(path):
    path.write_text("")
    with pytest.raises(transcript.UnsupportedProvider):
        last_answer("codex", path)


class TestTail:
    @pytest.fixture
    def windows(self, monkeypatch):
        """A small tail, and the offsets the file was read from."""
        offsets = []
        real = transcript.open_reader

        def spy(provider, path, offset=None, since=None):
            offsets.append(offset)
            return real(provider, path, offset, since)

        monkeypatch.setattr(transcript, "open_reader", spy)
        monkeypatch.setattr(transcript, "TAIL_START", 1000)
        monkeypatch.setattr(transcript, "TAIL_CAP", 50_000)
        return offsets

    def test_only_the_tail_is_read(self, path, windows):
        path.write_text("".join(turns(200)))
        assert last_answer("claude", path) == ["Done."]
        assert len(windows) == 1 and windows[0] >= path.stat().st_size - 1000

    @pytest.mark.parametrize("busy", [False, True])
    def test_a_run_longer_than_the_window_is_whole(self, path, windows, busy):
        blocks = [f"Part {i} " + "x" * 100 for i in range(30)]
        after = [END, user("next"), text("A remark.")] if busy else [END]
        path.write_text(
            "".join([*turns(50), user("q"), *(text(b) for b in blocks), *after])
        )
        assert last_answer("claude", path, busy) == blocks
        assert len(windows) > 1

    def test_whatever_byte_the_window_starts_on(self, path, windows, monkeypatch):
        """A run is never read without its beginning, wherever the window
        falls: in the run's first line, at its start, in the line before."""
        path.write_text("".join([user("q"), tool(), text("One."), text("Two."), END]))
        for size in range(1, path.stat().st_size + 2):
            monkeypatch.setattr(transcript, "TAIL_START", size)
            assert last_answer("claude", path) == ["One.", "Two."], size

    def test_a_huge_line_at_the_end(self, path, windows):
        path.write_text("".join([*turns(50), user("q"), tool(), result("y" * 9000)]))
        assert last_answer("claude", path) == ["Done."]

    def test_a_busy_turn_longer_than_the_window(self, path, windows):
        work = []
        for _ in range(20):
            work += [text("A remark."), tool(), result("z" * 300)]
        path.write_text("".join([*TURN, user("next"), *work]))
        assert last_answer("claude", path, busy=True) == ["Done."]

    def test_past_the_cap_there_is_no_answer(self, path, windows):
        path.write_text("".join([*TURN, user("q"), tool(), result("y" * 60_000)]))
        assert last_answer("claude", path) == []
        assert windows[-1] >= path.stat().st_size - 50_000

    def test_several_reads_of_the_file_make_one_window(
        self, path, windows, monkeypatch
    ):
        monkeypatch.setattr(transcript, "MAX_READ", 64)
        path.write_text("".join(turns(5)))
        assert last_answer("claude", path) == ["Done."]


# ---------------------------------------------------------------------------
# The routes
# ---------------------------------------------------------------------------

ANSWER = (
    "The first sentence is here. " + "Then a much longer second one follows it. " * 2
)
TARGET = "s:@1"


class Voice:
    """The voice server: what it was asked, and what it answers."""

    def __init__(self):
        self.asked = []
        self.error = None
        self.gate = None

    async def __call__(self, text, lang, *, config=None, **_):
        self.asked.append((text, lang))
        if self.gate is not None:
            await self.gate.wait()
        if self.error:
            raise self.error
        return f"<{text}>".encode()


@pytest.fixture
def voice(monkeypatch):
    fake = Voice()
    monkeypatch.setattr(tts, "synthesize", fake)
    monkeypatch.setenv("MERLIN_TTS_URL", "http://127.0.0.1:9/v1")
    for key in ("MERLIN_TTS_PROVIDER", "MERLIN_TTS_FORMAT", "MERLIN_SAAS_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    reading._readings.clear()
    monkeypatch.setattr(reading, "store", session.AudioStore())
    return fake


@pytest.fixture
def window(monkeypatch, path, voice):
    """A window's options, set by the test. Any write to it fails the test:
    a reading marks nothing, ``@voice`` least of all."""
    path.write_text("".join([user("q"), tool(), text(ANSWER), END]))
    options = {
        "@agent_state": "done",
        "@agent_provider": "claude",
        "@agent_transcript": str(path),
        "@agent_transcript_mark": "",
        "@agent_conv": "",
    }
    writes = []
    monkeypatch.setattr(sweep, "window_options", lambda t, n: dict(options))
    for name in ("set_window_option", "set_window_options", "unset_window_option"):
        monkeypatch.setattr(sweep, name, lambda *a: writes.append(a) or True)
    # The hooks do not matter to a reading: nothing goes into a prompt.
    monkeypatch.setattr(skills, "voice_hooks_installed", lambda: False)
    yield options
    assert writes == []
    assert session._sessions == {}


@pytest.fixture
def client(window):
    app = FastAPI()
    app.include_router(routes.api_router, prefix="/api/voice")
    with TestClient(app) as c:
        yield c


def readable(client, target=TARGET):
    r = client.get("/api/voice/readable", params={"target": target})
    assert r.status_code == 200
    return r.json()


def read(client, lang="en"):
    r = client.post("/api/voice/read", json={"target": TARGET, "lang": lang})
    assert r.status_code == 200, r.text
    return r.json()


def piece(client, made, index):
    return client.get(f"/api/voice/read/{made['id']}/{index}")


class TestRoutes:
    def test_the_pieces_in_order_each_synthesized_when_asked(self, client, voice):
        assert readable(client) == {"available": True, "reason": None}
        made = read(client)
        assert voice.asked == []
        expected = reading.cut([ANSWER], "en")
        assert made["pieces"] == len(expected) > 1
        for i, said in enumerate(expected):
            r = piece(client, made, i)
            assert r.status_code == 200
            assert r.content == f"<{said}>".encode()
            assert r.headers["cache-control"] == "no-store"
            assert r.headers["content-type"] == "audio/wav"
            assert len(voice.asked) == i + 1
        # Asked again while its audio is held: not synthesized again.
        assert piece(client, made, 0).content == f"<{expected[0]}>".encode()
        assert len(voice.asked) == len(expected)

    def test_the_text_is_cut_as_voice_mode_cuts_it(self):
        blocks = ["**One** line.\n\n| a | b |\n", "```py\nx\n```\nThe end."]
        chunker = speech.Chunker()
        expected = []
        for block in blocks:
            cleaned = speech.speakable(block, "fr")
            expected += chunker.feed(cleaned + "\n") + chunker.flush()
        assert reading.cut(blocks, "fr") == expected
        assert speech.CODE_PHRASE["fr"] in expected

    def test_the_language_is_the_one_asked(self, client, voice):
        piece(client, read(client, "fr"), 0)
        assert voice.asked[0][1] == "fr"

    def test_the_answer_is_the_one_at_the_tap(self, client, voice, path):
        made = read(client)
        with open(path, "a") as f:
            f.write(user("next") + text("Something else.") + END)
        piece(client, made, 0)
        assert voice.asked[0][0] == reading.cut([ANSWER], "en")[0]
        piece(client, read(client), 0)
        assert voice.asked[1][0] == "Something else."

    def test_busy_reads_the_answer_before(self, client, window, path):
        with open(path, "a") as f:
            f.write(user("next") + text("A remark.") + tool())
        window["@agent_state"] = "busy"
        assert read(client)["pieces"] == len(reading.cut([ANSWER], "en"))

    @pytest.mark.parametrize(
        ("change", "reason"),
        [
            ({"@agent_provider": "codex"}, "Claude Code only"),
            ({"@agent_provider": ""}, "No Claude Code session"),
            ({"@agent_transcript": ""}, reading.NOTHING_TO_READ),
            ({"@agent_transcript": "/nowhere/x.jsonl"}, reading.NOTHING_TO_READ),
        ],
    )
    def test_a_window_that_cannot_be_read(self, client, window, change, reason):
        window.update(change)
        self.refused(client, reason)

    def test_an_answer_with_nothing_to_say(self, client, path):
        path.write_text(user("q") + text("| a | b |\n| - | - |") + END)
        self.refused(client, reading.NOTHING_TO_READ)

    def test_a_window_that_is_gone(self, client, monkeypatch):
        monkeypatch.setattr(sweep, "window_options", lambda t, n: None)
        self.refused(client, "gone")

    def test_no_voice_server(self, client, monkeypatch):
        monkeypatch.delenv("MERLIN_TTS_URL")
        self.refused(client, "No voice server")

    def test_a_format_the_browser_cannot_play(self, client, monkeypatch):
        monkeypatch.setenv("MERLIN_TTS_FORMAT", "pcm")
        self.refused(client, "cannot be played")

    def refused(self, client, reason):
        got = readable(client)
        assert got["available"] is False and reason in got["reason"]
        r = client.post("/api/voice/read", json={"target": TARGET, "lang": "en"})
        assert r.status_code == 409 and reason in r.json()["error"]

    def test_a_malformed_target(self, client):
        r = client.get("/api/voice/readable", params={"target": "nonsense"})
        assert r.status_code == 400
        r = client.post("/api/voice/read", json={"target": "nonsense"})
        assert r.status_code == 400

    def test_an_unknown_reading_or_piece(self, client, voice):
        made = read(client)
        assert piece(client, {"id": "nope"}, 0).status_code == 404
        assert piece(client, made, made["pieces"]).status_code == 404
        assert piece(client, made, -1).status_code == 404
        assert voice.asked == []

    def test_a_failed_piece_says_why_and_can_be_asked_again(
        self, client, voice, caplog
    ):
        made = read(client)
        said = reading.cut([ANSWER], "en")[0]
        # A voice server may quote what it was given: not in the log.
        voice.error = tts.TtsRefused(f"refused: {said}", "The voice service said no")
        with caplog.at_level(logging.DEBUG):
            r = piece(client, made, 0)
        assert r.status_code == 502
        assert r.json() == {"error": "The voice service said no"}
        assert "The voice service said no" in caplog.text
        assert said not in caplog.text
        voice.error = None
        assert piece(client, made, 0).content == f"<{said}>".encode()


# ---------------------------------------------------------------------------
# Bounds
# ---------------------------------------------------------------------------


class TestBounds:
    def test_two_requests_at_once_make_one_synthesis(self, window, voice):
        async def go():
            voice.gate = asyncio.Event()
            made, _ = await reading.start(TARGET, "en")
            first = asyncio.create_task(reading.audio(made, 0))
            second = asyncio.create_task(reading.audio(made, 0))
            while not voice.asked:
                await asyncio.sleep(0)
            # One of them goes away: the other still gets its audio.
            first.cancel()
            voice.gate.set()
            return await second

        assert asyncio.run(go()) == (
            f"<{reading.cut([ANSWER], 'en')[0]}>".encode(),
            "audio/wav",
        )
        assert len(voice.asked) == 1

    def test_the_oldest_reading_goes_with_its_audio(self, window, voice, monkeypatch):
        monkeypatch.setattr(reading, "MAX_READINGS", 2)

        async def go():
            first, _ = await reading.start(TARGET, "en")
            second, _ = await reading.start(TARGET, "en")
            await reading.audio(second, 0)
            await reading.audio(first, 0)  # used last: the second goes
            await reading.start(TARGET, "en")
            assert await reading.audio(second, 0) is None
            assert await reading.audio(first, 0) is not None

        asyncio.run(go())
        assert len(reading._readings) == 2
        assert len(reading.store) == 1

    def test_a_reading_expires_after_its_last_use(self, window, voice, monkeypatch):
        clock = [1000.0]
        monkeypatch.setattr(reading.time, "monotonic", lambda: clock[0])

        async def go():
            made, _ = await reading.start(TARGET, "en")
            for i in range(2):
                clock[0] += reading.READING_TTL - 1
                assert await reading.audio(made, i) is not None
            clock[0] += reading.READING_TTL + 1
            assert await reading.audio(made, 0) is None

        asyncio.run(go())
        assert len(reading._readings) == 0 and len(reading.store) == 0

    def test_audio_is_bounded_and_never_in_the_sessions_store(
        self, window, voice, monkeypatch
    ):
        monkeypatch.setattr(reading, "store", session.AudioStore(max_bytes=60))
        kept = session.store.put(b"a conversation's clip", "audio/wav")

        async def go():
            made, pieces = await reading.start(TARGET, "en")
            for i in range(pieces):
                assert await reading.audio(made, i) is not None
            asked = len(voice.asked)
            # Evicted: synthesized again rather than lost.
            assert await reading.audio(made, 0) is not None
            assert len(voice.asked) == asked + 1

        asyncio.run(go())
        assert reading.store.total_bytes <= 60
        assert session.store.get(kept) is not None
        assert len(session.store) == 1
        session.store.drop([kept])

    def test_a_reading_dropped_while_it_synthesizes_leaves_no_audio(
        self, window, voice, monkeypatch
    ):
        monkeypatch.setattr(reading, "MAX_READINGS", 1)

        async def go():
            voice.gate = asyncio.Event()
            made, _ = await reading.start(TARGET, "en")
            asked = asyncio.create_task(reading.audio(made, 0))
            while not voice.asked:
                await asyncio.sleep(0)
            await reading.start(TARGET, "en")
            voice.gate.set()
            assert await asked is not None

        asyncio.run(go())
        assert len(reading.store) == 0
