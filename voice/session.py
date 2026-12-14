"""Voice sessions: one per terminal window in voice mode.

A session follows its window's agent and turns what it does into control
frames for the pages (``{"type": "voice", "event": ..., "target": ...}``):

- it tails the agent's transcript (``voice/transcript.py``) for the user's
  prompt, the assistant's text and its tool calls, and the end of the turn;
- it watches ``@agent_state`` with a light poll for ``ask`` and for a turn that
  ends without a ``turn_duration`` line (Esc writes ``idle``);
- it makes the answer speakable, cuts it into pieces and synthesizes them in
  order through the TTS endpoint, at most a few ahead of what the page has
  fetched, into a small in-memory audio store the page reads by unguessable id.

Two clocks run side by side. The *watch* follows the transcript: a turn starts
with a prompt (or the agent going busy) and its end is queued when the
transcript says so. The *speaker* drains a FIFO of the turns' pieces and ends:
a turn whose generation is over may still have speech to deliver, and the next
turn's speech waits behind it, so nothing is dropped unless the user skips it.

Pages may come and go (a phone's socket drops in a car): the session keeps
running, waits for a page to fetch before synthesizing more, and ``snapshot()``
gives a reconnecting page its state back. A window that disappears stops its
session. ``@voice`` is set on start, cleared on stop, and cleared at server
startup for windows a previous process left marked.

Every tmux call and file read runs off the event loop.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import re
import secrets
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from board import sweep

from . import speech, transcript, tts

logger = logging.getLogger("merlin.voice")

POLL_INTERVAL = 0.25
# A turn whose agent left busy without a turn_duration line (Esc, a crash) is
# over once the state has stayed out of busy this long.
END_GRACE = 2.0
# A prompt sent by voice that no turn picked up in this long is given up on.
PROMPT_TIMEOUT = 20.0
# Clips synthesized ahead of what the page has fetched. The speaker waits,
# however long, for a fetch (or for an unfetched clip to expire) before making
# another one: the bound holds while no page is connected.
MAX_AHEAD = 3
# How often a waiting speaker looks again for clips that expired unfetched.
ROOM_RECHECK = 5.0
# Backpressure on the transcript itself: while this many pieces wait to be
# synthesized, or this many turns wait to be spoken, the watch stops reading
# the transcript (the reader keeps its place) and still watches the window.
MAX_QUEUED = 64
MAX_LIVE = 8
# Events taken from the transcript per poll, so one poll cannot overshoot.
POLL_EVENTS = 16
# One text block can still be huge: past this many waiting pieces, its turn
# says the rest is in the terminal and drops what follows.
HARD_QUEUED = 4 * MAX_QUEUED
# Clip records kept for a reconnecting page.
MAX_CLIPS = 24
EXCERPT_LINES = 8
# The ask sentence is a nicety: a slow voice server must not hold the watch.
ASK_DEADLINE = 5.0

PLAYABLE_FORMATS = {
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "opus": "audio/ogg",
    "aac": "audio/aac",
    "flac": "audio/flac",
}

# What the console shows, and so what the agent writes for: the value of
# @voice, which the voice context hook reads. "full" covers the terminal (a
# voice call, for the ear only); "dock" is a bar under a visible terminal.
VIEW_MARKS = {"full": "on", "dock": "screen"}

ASK_SENTENCE = {
    "en": "The agent needs your answer.",
    "fr": "L'agent a besoin de ta réponse.",
}

# Said once and thrown away when a session starts or changes language, so a
# cloud voice that went cold (a library voice takes seconds on its first
# request) is warm by the first answer.
WARM_UP_SENTENCE = {
    "en": "OK.",
    "fr": "D'accord.",
}
WARM_UP_PROVIDERS = frozenset({tts.ELEVENLABS, tts.CLOUD})

REST_IN_TERMINAL = {
    "en": "The rest is in the terminal.",
    "fr": "La suite est dans le terminal.",
}

TOOL_LABELS = {
    "WebSearch": "web search",
    "WebFetch": "reading a page",
    "Bash": "command",
    "Read": "reading",
    "Grep": "searching",
    "Glob": "finding files",
    "Edit": "editing",
    "MultiEdit": "editing",
    "Write": "writing",
    "NotebookEdit": "editing",
    "Agent": "subagent",
    "Task": "subagent",
    "TodoWrite": "planning",
    "Skill": "skill",
}

_WINDOW_FIELDS = (
    "@agent_state",
    "@agent_provider",
    "@agent_transcript",
    "@agent_transcript_mark",
    "@agent_conv",
)
_ANSI = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|[\x00-\x08\x0b-\x1f\x7f]"
)


def _boundary(path: Path, mark: str) -> tuple[int, datetime | None]:
    """Where a conversation found after start begins: the ``"<bytes>
    <epoch>"`` mark session-init stamped at its SessionStart. Without a mark
    (an agent whose hooks predate it), a file that exists is history up to
    now and one that does not exist yet is all new. Blocking."""
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    parts = mark.split()
    if len(parts) == 2 and all(p.isdigit() for p in parts):
        offset = int(parts[0])
        since = datetime.fromtimestamp(int(parts[1]), UTC)
        return (offset if offset <= size else 0), since
    return size, None


def tool_label(name: str) -> str:
    """A short label for a tool call (an MCP tool shows its own name)."""
    return TOOL_LABELS.get(name) or name.rsplit("__", 1)[-1] or "tool"


def pane_excerpt(raw: str | None, lines: int = EXCERPT_LINES) -> str:
    """The bottom of a pane, without escapes or control characters and
    without trailing blank lines."""
    if not raw:
        return ""
    rows = [_ANSI.sub("", row).rstrip() for row in raw.splitlines()]
    while rows and not rows[-1]:
        rows.pop()
    return "\n".join(rows[-lines:])


# ---------------------------------------------------------------------------
# Audio store
# ---------------------------------------------------------------------------


@dataclass
class _Clip:
    data: bytes
    content_type: str
    created: float


class AudioStore:
    """Synthesized clips by unguessable id, bounded in bytes and in age."""

    def __init__(self, max_bytes: int = 32 * 1024 * 1024, ttl: float = 600.0):
        self.max_bytes = max_bytes
        self.ttl = ttl
        self._clips: OrderedDict[str, _Clip] = OrderedDict()
        self._bytes = 0

    def __len__(self) -> int:
        return len(self._clips)

    def __contains__(self, clip_id: object) -> bool:
        self._evict()
        return clip_id in self._clips

    @property
    def total_bytes(self) -> int:
        return self._bytes

    def put(self, data: bytes, content_type: str) -> str:
        clip_id = secrets.token_urlsafe(18)
        self._clips[clip_id] = _Clip(data, content_type, time.monotonic())
        self._bytes += len(data)
        self._evict()
        return clip_id

    def get(self, clip_id: str) -> tuple[bytes, str] | None:
        self._evict()
        clip = self._clips.get(clip_id)
        return (clip.data, clip.content_type) if clip else None

    def drop(self, clip_ids) -> None:
        for clip_id in list(clip_ids):
            clip = self._clips.pop(clip_id, None)
            if clip:
                self._bytes -= len(clip.data)

    def _evict(self) -> None:
        now = time.monotonic()
        while self._clips:
            clip_id, clip = next(iter(self._clips.items()))
            if now - clip.created <= self.ttl and self._bytes <= self.max_bytes:
                break
            self._clips.pop(clip_id)
            self._bytes -= len(clip.data)


store = AudioStore()


# ---------------------------------------------------------------------------
# Frames and background tasks
# ---------------------------------------------------------------------------

Broadcast = Callable[[dict], Awaitable[None]]


async def _broadcast_to_pages(payload: dict) -> None:
    from terminal import routes as terminal_routes

    await terminal_routes.broadcast_control(payload)


# Tasks started without an owner to await them (a session stopping itself):
# held here so they are not garbage collected mid-run.
_background: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------


class StartRefused(Exception):
    """Voice mode cannot start for this window; the message says why."""


_turn_ids = itertools.count(1)


@dataclass
class _Turn:
    id: int = field(default_factory=lambda: next(_turn_ids))
    started: float = field(default_factory=time.monotonic)
    saw_busy: bool = False
    idle_since: float | None = None
    # Generation is over: the end is queued behind the turn's pieces.
    end_queued: bool = False
    # The speaker reached the end: the turn is gone.
    finished: bool = False
    skipped: bool = False
    truncated: bool = False
    spoke: bool = False
    chunker: speech.Chunker = field(default_factory=speech.Chunker)


# Queued after a turn's last piece: (turn, _END).
_END = object()

# The messages a session remembers by id, so a say retried after its answer
# was lost is not typed again.
MAX_MESSAGES = 32


@dataclass
class Message:
    """A message the page sent to the window, by the id it gave it. The lock
    makes a retry that arrives while the first request still types wait for
    it; ``typed`` and ``entered`` say how far it got, so a retry finishes the
    job instead of doing it again."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    typed: bool = False
    entered: bool = False


class VoiceSession:
    def __init__(
        self,
        target: str,
        lang: str,
        *,
        config: tts.TtsConfig,
        provider: str,
        broadcast: Broadcast = _broadcast_to_pages,
        audio: AudioStore | None = None,
        view: str = "full",
    ) -> None:
        self.target = target
        # Every frame carries the session id and a revision that only grows,
        # and the snapshot carries the revision it reflects: a page orders a
        # snapshot against the frames around it, and tells a new session on
        # the same window from the old one.
        self.id = secrets.token_urlsafe(9)
        self.rev = 0
        self.lang = lang
        self.view = view
        self.config = config
        self.provider = provider
        self.broadcast = broadcast
        self.audio = audio if audio is not None else store
        self.state = "listening"
        self.heard = ""
        self.activity = ""
        self.ask: dict | None = None
        self.clips: list[dict] = []
        # The turn the transcript is writing, and every turn not yet fully
        # spoken, oldest first (the generating one is last when it exists).
        self.turn: _Turn | None = None
        self.live: list[_Turn] = []
        self.prompt_sent_at: float | None = None
        # Whether `busy` may start a turn: not right after a turn ended while
        # the state still said busy (turn_duration lands before the Stop hook
        # writes done), only once the state has been seen out of busy.
        self._busy_starts_turn = True
        self.reader: transcript.TranscriptReader | None = None
        self._reader_key: tuple[str, str] | None = None
        # A conversation seen before its file existed: all of it is new.
        self._absent_key: tuple[str, str] | None = None
        self._queue: deque[tuple[_Turn, object]] = deque()
        self._queued_pieces = 0
        self._queue_event = asyncio.Event()
        self._fetched: set[str] = set()
        self._room_event = asyncio.Event()
        self._ask_audio: dict[str, bytes] = {}
        self._tasks: list[asyncio.Task] = []
        # The in-flight @voice write: a cancelled start must let it land
        # before clearing it, or the clear could run first.
        self._marking: asyncio.Future | None = None
        self._warm_up: asyncio.Task | None = None
        self._stopped = False
        self._messages: OrderedDict[str, Message] = OrderedDict()

    # -- lifecycle ---------------------------------------------------------

    async def start(self) -> None:
        """Mark the window, anchor the transcript, start the tasks. Anything
        failing or cancelled on the way rolls all of it back."""
        try:
            self._marking = asyncio.ensure_future(
                asyncio.to_thread(
                    sweep.set_window_option,
                    self.target,
                    "@voice",
                    VIEW_MARKS[self.view],
                )
            )
            if not await asyncio.shield(self._marking):
                raise StartRefused("Could not mark the window for voice mode")
            # Anchor the transcript now: everything written before voice mode
            # turned on is history, everything after is followed.
            window = await asyncio.to_thread(
                sweep.window_options, self.target, _WINDOW_FIELDS
            )
            if window is not None:
                await self._open_reader(window, initial=True)
            if self._stopped:
                raise StartRefused("Voice mode was turned off while starting")
            self._tasks = [
                asyncio.create_task(self._watch(), name=f"voice-watch {self.target}"),
                asyncio.create_task(self._speak(), name=f"voice-speak {self.target}"),
            ]
            self._start_warm_up()
            await self._set_state("listening")
        except BaseException:
            await asyncio.shield(self._teardown())
            raise

    async def _teardown(self) -> None:
        """Cancel the tasks, clear the mark, drop the audio. Idempotent."""
        self._stopped = True
        current = asyncio.current_task()
        tasks = [*self._tasks, *([self._warm_up] if self._warm_up else [])]
        for task in tasks:
            if task is not current:
                task.cancel()
        for task in tasks:
            if task is not current:
                try:
                    await task
                except BaseException:
                    pass
        if self._marking is not None:
            await asyncio.wait([self._marking])
        await asyncio.to_thread(sweep.unset_window_option, self.target, "@voice")
        self.audio.drop(c["id"] for c in self.clips)
        self.clips = []
        self._queue.clear()

    async def stop(self, reason: str = "") -> None:
        if self._stopped and not self._tasks:
            return
        await self._teardown()
        self._tasks = []
        if _sessions.get(self.target) is self:
            _sessions.pop(self.target, None)
        self.state = "off"
        await self._send("state", state="off", reason=reason)

    @property
    def stopped(self) -> bool:
        return self._stopped

    # -- frames --------------------------------------------------------------

    def _next_rev(self) -> int:
        self.rev += 1
        return self.rev

    async def _send(self, event: str, **fields) -> None:
        rev = fields.pop("rev", None) or self._next_rev()
        try:
            await self.broadcast(
                {
                    "type": "voice",
                    "event": event,
                    "target": self.target,
                    "session": self.id,
                    "rev": rev,
                    **fields,
                }
            )
        except Exception:
            logger.exception("voice frame failed: %s", event)

    async def _set_state(self, state: str) -> None:
        self.state = state
        await self._send("state", state=state)

    def snapshot(self) -> dict:
        """Everything a page that just (re)connected needs to pick up. Clips
        whose audio expired are left out."""
        return {
            "active": not self._stopped,
            "target": self.target,
            "session": self.id,
            "rev": self.rev,
            "lang": self.lang,
            "state": self.state,
            "heard": self.heard,
            "activity": self.activity,
            "ask": self.ask,
            "clips": [c for c in self.clips if c["id"] in self.audio],
            "turn": self.turn is not None,
        }

    # -- page actions -------------------------------------------------------

    def mark_fetched(self, clip_id: str) -> None:
        if any(c["id"] == clip_id for c in self.clips):
            self._fetched.add(clip_id)
            self._room_event.set()

    async def skip(self, turn_id: int | None = None) -> None:
        """Drop the rest of one answer; listening resumes when that turn ends.

        ``turn_id``: the answer the page is playing. Its synthesis may be
        over while its audio still plays, so it is looked up by id, never
        guessed: a newer turn being written stays intact. Without an id, the
        oldest turn not yet fully spoken. Idempotent."""
        if turn_id is None:
            turn = next((t for t in self.live if not t.skipped), None)
        else:
            turn = next((t for t in self.live if t.id == turn_id), None)
        if turn is not None:
            if not turn.skipped:
                self._drop_turn(turn)
        elif turn_id is not None:
            # Fully synthesized already: its unfetched clips still hold the
            # prefetch bound, so they go.
            self._drop_clips(lambda c: c["turn"] == turn_id)

    async def silence(self) -> None:
        """Drop every answer waiting to be spoken (the agent was stopped)."""
        for turn in list(self.live):
            if not turn.skipped:
                self._drop_turn(turn)
        self._drop_clips(lambda c: True)

    def message(self, message_id: str | None) -> Message:
        """The record of the message with this id, made on first sight; the
        last ``MAX_MESSAGES`` ids are remembered. Without an id (an older
        page), a fresh record every time."""
        if not message_id:
            return Message()
        found = self._messages.get(message_id)
        if found is None:
            found = self._messages[message_id] = Message()
            while len(self._messages) > MAX_MESSAGES:
                self._messages.popitem(last=False)
        else:
            self._messages.move_to_end(message_id)
        return found

    async def note_dictation(self, text: str | None, error: str | None) -> None:
        """The voice utterance this session's page uploaded was transcribed."""
        if error or not (text or "").strip():
            await self._send("error", message=error or "Nothing heard, try again")
            if self.turn is None:
                await self._set_state("listening")
            return
        self.prompt_sent_at = time.monotonic()
        if self.turn is None and self.state != "thinking":
            await self._set_state("thinking")

    def set_lang(self, lang: str) -> None:
        changed = lang != self.lang
        self.lang = lang
        if changed and not self._stopped:
            self._start_warm_up()

    # -- warm-up --------------------------------------------------------------

    def _start_warm_up(self) -> None:
        """Warm the voice for the session's language in the background: never
        awaited by start, and a failure is only logged. Only for the cloud
        providers (a local server has no cold voice to wake)."""
        if self.config.provider not in WARM_UP_PROVIDERS:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._warm_up is not None:
            self._warm_up.cancel()
        self._warm_up = asyncio.create_task(
            self._run_warm_up(self.lang), name=f"voice-warm-up {self.target}"
        )

    async def _run_warm_up(self, lang: str) -> None:
        sentence = WARM_UP_SENTENCE.get(lang, WARM_UP_SENTENCE["en"])
        started = time.monotonic()
        try:
            await tts.synthesize(sentence, lang, config=self.config)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning("voice warm-up (%s) failed: %s", lang, e)
            return
        logger.info(
            "voice warm-up (%s) took %.0f ms", lang, (time.monotonic() - started) * 1000
        )

    async def set_view(self, view: str) -> bool:
        """Say what the console shows now: the agent's next prompt follows."""
        if view == self.view:
            return True
        ok = await asyncio.to_thread(
            sweep.set_window_option, self.target, "@voice", VIEW_MARKS[view]
        )
        if ok:
            self.view = view
        return ok

    # -- the watch loop -----------------------------------------------------

    async def _watch(self) -> None:
        try:
            while not self._stopped:
                window = await asyncio.to_thread(
                    sweep.window_options, self.target, _WINDOW_FIELDS
                )
                if window is None:
                    _spawn(stop_session(self.target, "The window was closed", self))
                    return
                await self._follow(window)
                await asyncio.sleep(POLL_INTERVAL)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("voice session failed: %s", self.target)
            await self._send("error", message="Voice mode failed, see Merlin logs")
            _spawn(stop_session(self.target, "Voice mode failed", self))

    async def _open_reader(self, window: dict[str, str], initial: bool = False) -> None:
        """Follow the window's current transcript.

        At start, from its end: what was said before voice mode is history.
        A conversation that appears later (``/clear``, resume) is read from
        the mark session-init stamped at its SessionStart (the file's size and
        the time then), however late the watch notices it: its first turn is
        never lost, and the history a resume brings is never read aloud."""
        key = (window["@agent_transcript"], window["@agent_conv"])
        if key == self._reader_key:
            return
        path = await asyncio.to_thread(transcript.find_transcript, self.provider, *key)
        if path is None or not await asyncio.to_thread(path.exists):
            # Not written yet (a /clear file appears with its first prompt).
            if not initial:
                self._absent_key = key
            if path is None:
                return
        if self.reader is None or self.reader.path != path:
            if initial:
                offset, since = None, None
            elif self._absent_key == key:
                offset, since = 0, None
            else:
                offset, since = await asyncio.to_thread(
                    _boundary, path, window["@agent_transcript_mark"]
                )
            self.reader = await asyncio.to_thread(
                transcript.open_reader, self.provider, path, offset, since
            )
        self._reader_key = key

    def _backlogged(self) -> bool:
        return self._queued_pieces >= MAX_QUEUED or len(self.live) >= MAX_LIVE

    async def _follow(self, window: dict[str, str]) -> None:
        await self._open_reader(window)
        caught_up = True
        if self.reader is not None:
            if not self._backlogged():
                for event in await asyncio.to_thread(self.reader.poll, POLL_EVENTS):
                    await self._on_event(event)
            caught_up = await asyncio.to_thread(self.reader.caught_up)
        await self._on_agent_state(window["@agent_state"], caught_up)

    async def _begin_turn(self) -> _Turn:
        """The turn the transcript is writing, started if there is none. A
        turn whose end is queued is over for the transcript: what comes now
        belongs to the next one, while its speech keeps its place in line."""
        if self.turn is not None and not self.turn.end_queued:
            return self.turn
        turn = _Turn()
        self.turn = turn
        self.live.append(turn)
        self.prompt_sent_at = None
        self.activity = ""
        self.ask = None
        if len(self.live) == 1:
            await self._set_state("thinking")
        return turn

    async def _on_event(self, event: transcript.Event) -> None:
        if event.kind == "user_prompt":
            await self._begin_turn()
            self.heard = event.text
            await self._send("heard", text=event.text)
        elif event.kind == "tool_use":
            await self._begin_turn()
            self.activity = tool_label(event.text)
            await self._send("activity", label=self.activity)
        elif event.kind == "assistant_text":
            turn = await self._begin_turn()
            if turn.skipped or turn.truncated:
                return
            # A text block is complete when it lands: speak all of it now,
            # so the sentence said before a long tool run is heard before the
            # run, not after it.
            text = speech.speakable(event.text, self.lang)
            for piece in turn.chunker.feed(text + "\n") + turn.chunker.flush():
                self._enqueue(turn, piece)
        elif event.kind == "turn_end":
            await self._end_turn()

    def _enqueue(self, turn: _Turn, piece: str) -> None:
        if turn.truncated:
            return
        if self._queued_pieces >= HARD_QUEUED:
            # One text block too long to wait for: say where the rest is
            # (allowed past the bound, once per turn) and drop it.
            turn.truncated = True
            piece = REST_IN_TERMINAL.get(self.lang, REST_IN_TERMINAL["en"])
        self._queue.append((turn, piece))
        self._queued_pieces += 1
        self._queue_event.set()

    async def _end_turn(self) -> None:
        """Queue the end of the turn being written, once (a turn_duration line
        and the state fallback may both get here)."""
        turn = self.turn
        if turn is None or turn.end_queued:
            return
        turn.end_queued = True
        self._busy_starts_turn = False
        if not turn.skipped:
            for piece in turn.chunker.flush():
                self._enqueue(turn, piece)
        self._queue.append((turn, _END))
        self._queue_event.set()

    async def _on_agent_state(self, state: str, caught_up: bool = True) -> None:
        """Follow ``@agent_state``. ``caught_up``: the transcript has been read
        to its end. The fallback that ends a turn without a turn_duration line
        waits for it, or it would end the turn ahead of lines not read yet
        (the turn's own end among them) while the speech is backlogged."""
        now = time.monotonic()
        if state == "ask":
            if not self._backlogged():
                await self._begin_turn()
            if self.state != "ask":
                await self._enter_ask()
            return
        if self.state == "ask":
            self.ask = None
            speaking = any(t.spoke and not t.skipped for t in self.live)
            await self._set_state("speaking" if speaking else "thinking")
        if state == "busy":
            if self.turn is None or self.turn.end_queued:
                # The transcript will start the turn once reading resumes.
                if not self._busy_starts_turn or self._backlogged():
                    return
            turn = await self._begin_turn()
            turn.saw_busy = True
            turn.idle_since = None
            return
        self._busy_starts_turn = True
        turn = self.turn
        if turn is not None and not turn.end_queued:
            if turn.idle_since is None:
                turn.idle_since = now
            ended = turn.saw_busy and now - turn.idle_since >= END_GRACE
            # No hooks at all: never busy, so give it longer before ending.
            stale = not turn.saw_busy and now - turn.started >= PROMPT_TIMEOUT
            if (ended or stale) and caught_up:
                await self._end_turn()
        elif (
            turn is None
            and self.prompt_sent_at
            and now - self.prompt_sent_at >= PROMPT_TIMEOUT
        ):
            self.prompt_sent_at = None
            await self._send("error", message="The agent did not take the prompt")
            await self._set_state("listening")

    async def _enter_ask(self) -> None:
        session_name, window_id = self.target.split(":", 1)
        raw = await asyncio.to_thread(sweep.capture_pane, session_name, window_id)
        audio_id = None
        sentence = ASK_SENTENCE.get(self.lang, ASK_SENTENCE["en"])
        data = self._ask_audio.get(self.lang)
        if data is None:
            try:
                data = await tts.synthesize(
                    sentence, self.lang, config=self.config, deadline=ASK_DEADLINE
                )
                self._ask_audio[self.lang] = data
            except tts.TtsError as e:
                logger.warning("voice ask sentence: %s", e)
        if data is not None:
            audio_id = self.audio.put(data, self._content_type())
        self.ask = {"excerpt": pane_excerpt(raw), "text": sentence, "audio": audio_id}
        self.state = "ask"
        await self._send("ask", **self.ask)
        await self._send("state", state="ask")

    # -- the speaker ----------------------------------------------------------

    def _content_type(self) -> str:
        return PLAYABLE_FORMATS.get(self.config.format, "application/octet-stream")

    def _drop_turn(self, turn: _Turn) -> None:
        """Skip one turn: its queued pieces and the clips the page has not
        fetched go; its end stays queued so the page hears the turn end."""
        turn.skipped = True
        kept: deque[tuple[_Turn, object]] = deque()
        for item in self._queue:
            if item[0] is turn and item[1] is not _END:
                self._queued_pieces -= 1
            else:
                kept.append(item)
        self._queue = kept
        self._drop_clips(lambda c: c["turn"] == turn.id)
        self._queue_event.set()

    def _drop_clips(self, which) -> None:
        """Forget the clips the page has not fetched among ``which``."""
        dropped = [
            c["id"] for c in self.clips if which(c) and c["id"] not in self._fetched
        ]
        self.audio.drop(dropped)
        self.clips = [c for c in self.clips if c["id"] not in dropped]
        self._room_event.set()

    def _unfetched(self) -> int:
        return sum(
            1
            for c in self.clips
            if c["id"] not in self._fetched and c["id"] in self.audio
        )

    async def _wait_for_room(self, turn: _Turn) -> None:
        """Wait until fewer than MAX_AHEAD clips are waiting for the page, or
        the turn is skipped. No deadline: with no page, synthesis stops."""
        while not turn.skipped:
            # Clear before counting: a fetch landing after the count still
            # sets the event, so the wait below cannot miss it.
            self._room_event.clear()
            if self._unfetched() < MAX_AHEAD:
                return
            try:
                await asyncio.wait_for(self._room_event.wait(), ROOM_RECHECK)
            except TimeoutError:
                pass  # look again: an unfetched clip may have expired

    async def _next_item(self) -> tuple[_Turn, object]:
        while not self._queue:
            self._queue_event.clear()
            await self._queue_event.wait()
        turn, item = self._queue.popleft()
        if item is not _END:
            self._queued_pieces -= 1
        return turn, item

    def _prune_clips(self) -> None:
        """Keep the clip records a reconnecting page could still use."""
        live = {t.id for t in self.live}
        self.clips = [
            c
            for c in self.clips
            if c["id"] in self.audio
            and not (c["id"] in self._fetched and c["turn"] not in live)
        ]
        while len(self.clips) > MAX_CLIPS:
            oldest_fetched = next(
                (c for c in self.clips if c["id"] in self._fetched), self.clips[0]
            )
            self.clips.remove(oldest_fetched)
        self._fetched &= {c["id"] for c in self.clips}

    async def _finish_turn(self, turn: _Turn) -> None:
        turn.finished = True
        if turn in self.live:
            self.live.remove(turn)
        self._prune_clips()
        await self._send("turn_end", turn=turn.id)
        if self.turn is turn:
            self.turn = None
            self.activity = ""
        if self.state == "ask":
            return
        if not self.live:
            await self._set_state("listening")
        elif not any(t.spoke for t in self.live):
            await self._set_state("thinking")

    async def _speak(self) -> None:
        while True:
            turn, item = await self._next_item()
            if item is _END:
                await self._finish_turn(turn)
                continue
            if turn.skipped:
                continue
            await self._wait_for_room(turn)
            if turn.skipped:
                continue
            assert isinstance(item, str)
            try:
                data = await tts.synthesize(item, self.lang, config=self.config)
            except tts.TtsError as e:
                logger.warning("voice synthesis failed: %s", e)
                self._drop_turn(turn)
                await self._send("error", message=e.public)
                await self._set_state("error")
                continue
            if turn.skipped:
                continue
            clip = {
                "id": self.audio.put(data, self._content_type()),
                "text": item,
                "turn": turn.id,
                "rev": self._next_rev(),
            }
            self.clips.append(clip)
            self._prune_clips()
            await self._send("say", **clip)
            if not turn.spoke:
                turn.spoke = True
                if self.state != "ask":
                    await self._set_state("speaking")


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_sessions: dict[str, VoiceSession] = {}
# One lock per window: a start and a stop for the same window never overlap,
# and a double tap gets the session the first tap made.
_locks: dict[str, asyncio.Lock] = {}


def _lock(target: str) -> asyncio.Lock:
    lock = _locks.get(target)
    if lock is None:
        lock = _locks[target] = asyncio.Lock()
    return lock


def get(target: str) -> VoiceSession | None:
    return _sessions.get(target)


async def start_session(
    target: str,
    lang: str,
    *,
    broadcast: Broadcast = _broadcast_to_pages,
    view: str = "full",
) -> VoiceSession:
    """Start voice mode on a window, or return its running session (with the
    language and the view updated). Raises StartRefused with the reason it
    cannot run."""
    if not sweep.valid_target(target):
        raise StartRefused("Not a terminal window")
    async with _lock(target):
        existing = _sessions.get(target)
        if existing is not None and not existing.stopped:
            existing.set_lang(lang)
            await existing.set_view(view)
            return existing
        session = await _new_session(target, lang, broadcast, view)
        await session.start()  # rolls itself back on failure
        _sessions[target] = session
        return session


async def speakable_window(target: str) -> tuple[tts.TtsConfig, dict[str, str]]:
    """What speaking for a window needs, conversation or reading
    (``voice/reading.py``): a voice server configured with a format the
    browser plays, and a window that exists and runs Claude Code. Returns the
    config and the window's options, or raises StartRefused."""
    if not sweep.valid_target(target):
        raise StartRefused("Not a terminal window")
    config = tts.tts_config()
    if config is None:
        raise StartRefused(tts.unconfigured_reason())
    if config.format not in PLAYABLE_FORMATS:
        raise StartRefused(
            f"The voice format {config.format!r} cannot be played by the browser"
        )
    window = await asyncio.to_thread(sweep.window_options, target, _WINDOW_FIELDS)
    if window is None:
        raise StartRefused("The window is gone")
    provider = window["@agent_provider"]
    if provider == "codex":
        raise StartRefused("Voice mode works with Claude Code only for now")
    if provider != "claude":
        raise StartRefused("No Claude Code session in this window")
    return config, window


async def preflight(target: str) -> tuple[tts.TtsConfig, str]:
    """What start checks before it touches the window: it can be spoken for
    (``speakable_window``) and the hooks are current. Returns the config and
    the provider, or raises StartRefused with the reason. The Voice button
    asks this when the page shows a window, to say why it cannot start there."""
    from lib import skills

    config, window = await speakable_window(target)
    if not await asyncio.to_thread(skills.voice_hooks_installed):
        raise StartRefused(
            "Merlin's agent hooks are missing or out of date: "
            "merlin config agent-state-hooks auto, then restart Merlin and the agent"
        )
    return config, window["@agent_provider"]


async def _new_session(
    target: str, lang: str, broadcast: Broadcast, view: str = "full"
) -> VoiceSession:
    config, provider = await preflight(target)
    return VoiceSession(
        target, lang, config=config, provider=provider, broadcast=broadcast, view=view
    )


async def set_view(target: str, view: str) -> bool:
    """Set the view of the window's running session. False when none runs or
    the window did not take it. Under the window's lock: a write landing after
    a stop's clear would leave the window marked."""
    async with _lock(target):
        session = _sessions.get(target)
        if session is None or session.stopped:
            return False
        return await session.set_view(view)


async def stop_session(
    target: str, reason: str = "", only: VoiceSession | None = None
) -> bool:
    """Stop the window's session. ``only``: stop it only if it is still that
    session (a session stopping itself must not stop a newer one)."""
    async with _lock(target):
        session = _sessions.get(target)
        if only is not None and session is not only:
            if not only.stopped:
                await only.stop(reason)
            return False
        if session is None:
            # Nothing running here (a restart, or a stale page): still make
            # sure the window is not left marked.
            await asyncio.to_thread(sweep.unset_window_option, target, "@voice")
            return False
        await session.stop(reason)
        return True


async def stop_all() -> None:
    for target in list(_sessions):
        await stop_session(target, "Merlin is stopping")


def clear_stale_marks() -> list[str]:
    """Unset ``@voice`` on every window still marked (a previous process
    ended without stopping its sessions). Run at startup, off the loop."""
    cleared = []
    for target in sweep.windows_with_option("@voice"):
        if sweep.unset_window_option(target, "@voice"):
            cleared.append(target)
    return cleared


def find_clip(clip_id: str) -> tuple[bytes, str] | None:
    """A clip by id, marking it fetched for the session that made it."""
    found = store.get(clip_id)
    if found is not None:
        for session in _sessions.values():
            session.mark_fetched(clip_id)
    return found
