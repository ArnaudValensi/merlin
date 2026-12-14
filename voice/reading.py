"""Read the last answer of a window's agent aloud, without voice mode.

A reading is not a voice session: it marks no window, starts no task, sends no
frame and tells the agent nothing. The page asks for the last answer once
(``start``), gets an id and a number of pieces, then pulls their audio one by
one (``audio``). A piece is synthesized when it is first asked for, so what is
not listened to costs nothing.

Readings live in memory, bounded in number and in age since they were last
used. Their audio has a store of its own: a reading never evicts a
conversation's clip. The text goes to the voice server and nowhere else, the
log included.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field

from . import session, speech, transcript, tts

logger = logging.getLogger("merlin.voice")

MAX_READINGS = 16
READING_TTL = 600.0

NOTHING_TO_READ = "No answer to read in this window yet"


@dataclass
class Reading:
    pieces: list[str]
    lang: str
    config: tts.TtsConfig
    used: float = field(default_factory=time.monotonic)
    # By piece: its audio in the store (until it expires there), and its
    # synthesis in flight, which every request for the piece joins.
    clips: dict[int, str] = field(default_factory=dict)
    running: dict[int, asyncio.Task[bytes]] = field(default_factory=dict)


# The least recently used first.
_readings: OrderedDict[str, Reading] = OrderedDict()
store = session.AudioStore()


def cut(blocks: list[str], lang: str) -> list[str]:
    """The answer as voice mode says it: each text block cleaned and flushed."""
    chunker = speech.Chunker()
    pieces: list[str] = []
    for block in blocks:
        text = speech.speakable(block, lang)
        pieces += chunker.feed(text + "\n") + chunker.flush()
    return pieces


async def _last_answer(target: str, lang: str) -> tuple[tts.TtsConfig, list[str]]:
    """The voice and the pieces of the window's last answer as it is now.
    Raises StartRefused with the reason when there is nothing to read."""
    config, window = await session.speakable_window(target)
    provider = window["@agent_provider"]

    def read() -> list[str]:
        path = transcript.find_transcript(
            provider, window["@agent_transcript"], window["@agent_conv"]
        )
        if path is None:
            return []
        busy = window["@agent_state"] == "busy"
        return cut(transcript.last_answer(provider, path, busy), lang)

    pieces = await asyncio.to_thread(read)
    if not pieces:
        raise session.StartRefused(NOTHING_TO_READ)
    return config, pieces


async def check(target: str) -> None:
    """Raises StartRefused when the window has no answer to read."""
    await _last_answer(target, "en")


def _drop(reading_id: str) -> None:
    reading = _readings.pop(reading_id)
    store.drop(reading.clips.values())


def _evict() -> None:
    now = time.monotonic()
    while _readings:
        oldest, reading = next(iter(_readings.items()))
        if len(_readings) <= MAX_READINGS and now - reading.used <= READING_TTL:
            break
        _drop(oldest)


async def start(target: str, lang: str) -> tuple[str, int]:
    """Take the window's last answer now: its id and how many pieces it has."""
    config, pieces = await _last_answer(target, lang)
    reading_id = secrets.token_urlsafe(18)
    _readings[reading_id] = Reading(pieces, lang, config)
    _evict()
    return reading_id, len(pieces)


async def audio(reading_id: str, index: int) -> tuple[bytes, str] | None:
    """One piece's audio and its type, synthesized unless it is still held.
    None for an unknown reading or piece. Raises TtsError."""
    _evict()
    reading = _readings.get(reading_id)
    if reading is None or not 0 <= index < len(reading.pieces):
        return None
    reading.used = time.monotonic()
    _readings.move_to_end(reading_id)
    held = store.get(reading.clips.get(index, ""))
    if held is not None:
        return held
    task = reading.running.get(index)
    if task is None:
        task = asyncio.create_task(_synthesize(reading_id, reading, index))
        reading.running[index] = task
        # Read here too: nobody may be left to await it.
        task.add_done_callback(lambda t: t.cancelled() or t.exception())
    # Shielded: one request going away does not take the others' audio.
    return await asyncio.shield(task), _content_type(reading)


def _content_type(reading: Reading) -> str:
    return session.PLAYABLE_FORMATS[reading.config.format]


async def _synthesize(reading_id: str, reading: Reading, index: int) -> bytes:
    try:
        data = await tts.synthesize(
            reading.pieces[index], reading.lang, config=reading.config
        )
    except tts.TtsError as e:
        # Not the detail: a voice server may quote the text it was given.
        logger.warning("reading: synthesis failed (%s): %s", e.kind, e.public)
        raise
    finally:
        reading.running.pop(index, None)
    if _readings.get(reading_id) is reading:
        reading.clips[index] = store.put(data, _content_type(reading))
    return data
