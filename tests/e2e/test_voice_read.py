"""E2E: the Read button, which reads the last answer aloud without voice mode.

The window is a shell whose agent options and transcript the test writes, the
way Claude Code and its hooks do. Speech goes to a fake OpenAI-compatible
server in this process, which makes every piece last its own time: the length
of what the page plays says which piece it is, so the order heard is checked,
not only the order asked. The server, the routes, the frames of the terminal
socket and Web Audio run for real.

Run: uv run scripts.py test-e2e
Requires: chromium + tmux.
"""

import json
import re
import shutil
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright

from terminal_support import INPUT, open_terminal  # noqa: E402
from test_voice_console import (  # noqa: E402
    FAKE_MEDIA,
    _beep,
    _free_port,
    _option,
    _pump,
    _switch,
    _tmux,
)

pytestmark = pytest.mark.skipif(
    shutil.which("tmux") is None, reason="web terminal needs tmux"
)

TTS_PORT = _free_port()

MERLIN_OPTIONS = {
    # auto: voice mode wants the agent hooks, in the throwaway HOME.
    "config": "AGENT_STATE_HOOKS=auto\n",
    "extra_env": {
        "OPENAI_API_KEY": "sk-e2e-test",
        "MERLIN_TRANSCRIBE_FAKE": "dictated",
        "MERLIN_TTS_URL": f"http://127.0.0.1:{TTS_PORT}/v1",
    },
}


class _Tts(BaseHTTPRequestHandler):
    """Every piece ends with its number, and lasts 0.5 s plus 10 ms per number."""

    inputs: list[str] = []
    failures: list[int] = []  # statuses to answer before any audio
    gate = threading.Event()
    # In every sentence of the test that runs: a piece the one before left on
    # its way is answered and not counted.
    tag = ""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        status = 200
        if self.tag in body["input"]:
            type(self).inputs.append(body["input"])
            self.gate.wait(20)
            status = self.failures.pop(0) if self.failures else 200
        audio = b"{}"
        if status == 200:
            number = int((re.findall(r"\d+", body["input"]) or ["0"])[-1])
            audio = _beep(seconds=0.5 + number / 100)
        self.send_response(status)
        self.send_header("Content-Length", str(len(audio)))
        self.end_headers()
        try:
            self.wfile.write(audio)
        except OSError:
            pass

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def tts_server():
    server = ThreadingHTTPServer(("127.0.0.1", TTS_PORT), _Tts)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield _Tts
    server.shutdown()


@pytest.fixture
def tts(tts_server):
    tts_server.inputs = []
    tts_server.failures = []
    tts_server.tag = f"answer {uuid.uuid4().hex[:8]}"
    tts_server.gate.set()
    yield tts_server
    tts_server.gate.set()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=FAKE_MEDIA)
        yield b
        b.close()


# What the page did with the phone: the audio contexts, the clips started on
# them, the audio session (Safari's, stubbed), the mic and the screen lock. And
# what it knows of the windows: the last `windows` frame, and every /readable
# question, settled once the page has acted on its answer (a task of its own,
# after the promise callbacks of the answer).
SPY = """(() => {
    const spy = window.__spy = { contexts: [], starts: [], mic: [], sessions: [], locks: 0, windows: [], asks: [] };
    document.addEventListener("merlin:terminal-windows", (e) => { spy.windows = e.detail.windows; });
    const fetch = window.fetch;
    window.fetch = async (url, options) => {
        if (!String(url).includes("/api/voice/readable")) return fetch(url, options);
        const target = new URL(url, location.href).searchParams.get("target");
        const ask = { target: target, status: 0, settled: false };
        const settle = () => setTimeout(() => { ask.settled = true; });
        spy.asks.push(ask);
        let res;
        try { res = await fetch(url, options); } catch (e) { settle(); throw e; }
        ask.status = res.status;
        if (!res.ok) { settle(); return res; }
        const json = res.json.bind(res);
        res.json = () => json().finally(settle);
        return res;
    };
    window.AudioContext = class extends AudioContext {
        constructor(...a) { super(...a); spy.contexts.push(this); }
    };
    const start = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function (at) {
        spy.starts.push({ at: at, duration: this.buffer.duration });
        return start.apply(this, arguments);
    };
    let type = "auto";
    Object.defineProperty(navigator, "audioSession", { value: {
        get type() { return type; },
        set type(v) { type = v; spy.sessions.push(v); },
    } });
    Object.defineProperty(navigator, "wakeLock", { value: { request: async () => {
        spy.locks++;
        const lock = new EventTarget();
        lock.release = async () => { spy.locks--; lock.dispatchEvent(new Event("release")); };
        return lock;
    } } });
    const get = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = (c) => {
        spy.mic.push({
            session: type, reading: window.MerlinRead.look(),
            contexts: spy.contexts[0] ? spy.contexts[0].state : "none",
        });
        return get(c);
    };
})();"""


class Page:
    """A terminal page, and the pieces it asked for."""

    def __init__(self, browser, server, **context):
        context.setdefault("viewport", {"width": 1100, "height": 760})
        self.ctx = browser.new_context(permissions=["microphone"], **context)
        self.page = self.ctx.new_page()
        self.page.add_init_script(SPY)
        self.asked: list[int] = []
        self.page.on("request", self._request)

    def _request(self, request):
        found = re.search(r"/api/voice/read/[^/]+/(\d+)$", request.url)
        if found:
            self.asked.append(int(found.group(1)))

    def look(self, want, timeout=15000):
        self.page.wait_for_function(
            "want => window.MerlinRead.look() === want", arg=want, timeout=timeout
        )

    def shown(self, want=True):
        self.page.wait_for_selector(
            "#read-btn", state="visible" if want else "hidden", timeout=10000
        )

    def settled(self, target, state=None):
        """Until the page shows ``target``, has seen its agent in ``state``, and
        has acted on the answer to every question it asked, the last one
        about that window. The question a frame raises is asked as the
        frame is dispatched, so none is missed in between."""
        self.page.wait_for_function(
            """([target, state]) => {
                const { asks, windows } = window.__spy;
                const shown = windows.find(w => target.endsWith(":" + w.id));
                return window.MerlinTerminal.currentTarget() === target
                    && (state === null || (shown && shown.state === state))
                    && asks.length > 0 && asks.at(-1).target === target
                    && asks.every(a => a.settled);
            }""",
            arg=[target, state],
            timeout=10000,
        )

    def tap(self):
        self.page.click("#read-btn")

    def spy(self, expression):
        return self.page.evaluate(f"() => window.__spy.{expression}")

    def assert_over(self):
        """Nothing of a reading is left: the contexts are closed, the audio
        session and the screen lock given back, the button idle."""
        self.look("idle")
        self.page.wait_for_function(
            "() => window.__spy.contexts.every(c => c.state === 'closed')"
            " && window.__spy.locks === 0"
        )
        assert self.page.evaluate("() => navigator.audioSession.type") == "auto"
        assert self.page.get_attribute("#read-btn", "data-look") == "idle"


@pytest.fixture
def terminal(browser, server, tts):
    opened = Page(browser, server)
    open_terminal(opened.page, server)
    yield opened
    opened.ctx.close()


class Agent:
    """A window with a Claude Code agent, as its hooks and transcript show it."""

    def __init__(self, env, page, tmp_path):
        self.env = env
        self.transcript = tmp_path / f"{uuid.uuid4().hex}.jsonl"
        self.transcript.write_text("")
        session = page.evaluate("() => window.MerlinTerminal.currentSession()")
        self.target = _window(env, session)
        self.option("@agent_provider", "claude")
        self.option("@agent_transcript", str(self.transcript))
        self.option("@agent_state", "idle")

    def option(self, name, value):
        window = self.target.split(":", 1)[1]
        assert (
            _tmux(self.env, "set-option", "-w", "-t", window, name, value).returncode
            == 0
        )

    def write(self, kind, **fields):
        line = {"type": kind, "uuid": uuid.uuid4().hex, **fields}
        with open(self.transcript, "a") as f:
            f.write(json.dumps(line) + "\n")

    def says(self, text):
        self.write("assistant", message={"content": [{"type": "text", "text": text}]})

    def begins(self):
        self.option("@agent_state", "busy")
        self.write("user", message={"content": "a question"})
        self.says("A remark before the tool.")
        tool = {"type": "tool_use", "id": uuid.uuid4().hex, "name": "Bash"}
        self.write("assistant", message={"content": [tool]})

    def ends(self, text):
        self.says(text)
        self.write("system", subtype="turn_duration")
        self.option("@agent_state", "done")


def _window(env, session):
    made = _tmux(env, "new-window", "-d", "-t", session, "-P", "-F", "#{window_id}")
    return f"{session}:{made.stdout.strip()}"


def _sentences(n, start=1):
    """``n`` sentences long enough to be a piece each, ending with their number."""
    return [
        f"This is one sentence of {_Tts.tag}, and its number is {i}."
        for i in range(start, start + n)
    ]


@pytest.fixture
def agent(terminal, tmux_env, tmp_path):
    made = Agent(tmux_env, terminal.page, tmp_path)
    _switch(terminal.page, made.target)
    return made


def _answered(agent, terminal, n):
    agent.begins()
    agent.ends(" ".join(_sentences(n)))
    terminal.shown()


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


def test_a_tap_reads_the_whole_answer_in_order(terminal, agent, tts, tmux_env, server):
    page = terminal.page
    agent.begins()
    asked = page.request.get(
        f"{server}/api/voice/readable", params={"target": agent.target}
    )
    assert asked.json()["available"] is False
    terminal.settled(agent.target, "busy")
    assert not page.is_visible("#read-btn")

    said = _sentences(5)
    agent.ends(" ".join(said))
    terminal.shown()
    assert page.get_attribute("#read-btn", "aria-label") == "Read the last answer aloud"
    assert tts.inputs == []  # nothing is paid for before the tap

    page.focus(INPUT)
    tts.gate.clear()
    terminal.tap()
    terminal.look("loading")
    assert page.get_attribute("#read-btn", "data-look") == "loading"
    tts.gate.set()
    terminal.look("reading")
    assert page.is_visible("#read-btn .read-stop")
    assert not page.is_visible("#read-btn .read-speaker")
    assert "Stop" in (page.get_attribute("#read-btn", "aria-label") or "")
    assert page.evaluate("() => navigator.audioSession.type") == "playback"
    assert terminal.spy("locks") == 1
    terminal.assert_over()
    assert page.is_visible("#read-btn .read-speaker")

    # Each piece asked once, in order, and heard in order, end to end.
    assert tts.inputs == said
    assert terminal.asked == [0, 1, 2, 3, 4]
    starts = terminal.spy("starts")
    assert [round(s["duration"], 2) for s in starts] == [0.51, 0.52, 0.53, 0.54, 0.55]
    for before, after in zip(starts, starts[1:]):
        assert after["at"] == pytest.approx(before["at"] + before["duration"], abs=0.1)
        assert after["at"] >= before["at"] + before["duration"] - 1e-6

    # Not voice mode: no mic, no mark on the window, the keys still typed.
    assert terminal.spy("mic") == []
    assert _option(tmux_env, agent.target, "@voice") == ""
    assert page.evaluate("() => document.activeElement.id") == INPUT.lstrip("#")


def test_a_stop_is_immediate_and_asks_for_nothing_more(terminal, agent, tts):
    _answered(agent, terminal, 9)
    terminal.tap()
    _pump(terminal.page, lambda: len(tts.inputs) >= 3, "the pieces never came")
    terminal.look("reading")
    terminal.tap()
    terminal.assert_over()
    asked = len(tts.inputs)
    # At most the two pieces ahead of the one that played.
    assert asked <= 4
    # Longer than the pieces that were left to play.
    terminal.page.wait_for_timeout(2000)
    assert len(tts.inputs) == asked
    assert len(terminal.asked) == asked

    # The next tap starts over.
    terminal.tap()
    terminal.look("reading")
    assert terminal.asked[asked] == 0
    terminal.tap()
    terminal.assert_over()


def test_a_stop_while_the_voice_loads(terminal, agent, tts):
    _answered(agent, terminal, 3)
    tts.gate.clear()
    terminal.tap()
    _pump(terminal.page, lambda: len(tts.inputs) == 1, "the piece was never asked")
    terminal.look("loading")
    terminal.tap()
    terminal.assert_over()
    tts.gate.set()
    terminal.page.wait_for_timeout(1000)
    assert terminal.spy("starts") == []
    assert len(tts.inputs) == 1
    assert terminal.page.is_hidden("#nt-notice")


def test_two_taps_before_the_answer_came_start_nothing(terminal, agent, tts):
    _answered(agent, terminal, 3)
    terminal.page.evaluate(
        "() => { const b = document.getElementById('read-btn'); b.click(); b.click(); }"
    )
    terminal.assert_over()
    terminal.page.wait_for_timeout(500)
    assert tts.inputs == [] and terminal.spy("starts") == []


def test_the_reading_outlives_a_window_switch(terminal, agent, tts, tmux_env):
    page = terminal.page
    _answered(agent, terminal, 9)
    other = _window(tmux_env, agent.target.split(":")[0])
    terminal.tap()
    terminal.look("reading")
    _switch(page, other)
    terminal.settled(other)
    _pump(page, lambda: len(tts.inputs) >= 5, "the reading did not go on")
    assert page.is_visible("#read-btn .read-stop")
    terminal.tap()
    # Over: the button follows the window shown, which has no agent.
    terminal.assert_over()
    terminal.shown(False)
    _switch(page, agent.target)
    terminal.shown()


def test_a_late_answer_for_the_window_left_is_ignored(terminal, agent, tmux_env):
    page = terminal.page
    _answered(agent, terminal, 1)
    other = _window(tmux_env, agent.target.split(":")[0])
    _switch(page, other)
    terminal.settled(other)
    assert not page.is_visible("#read-btn")

    held = []
    asks = re.compile(f"/api/voice/readable.*{quote(agent.target, safe='')}$")
    page.route(asks, lambda route: held.append(route))
    _switch(page, agent.target)
    _pump(page, lambda: held, "the page never asked")
    _switch(page, other)
    page.wait_for_function(
        "t => { const a = window.__spy.asks.at(-1); return a.target === t && a.settled; }",
        arg=other,
    )
    assert terminal.spy("asks.filter(a => !a.settled).length") == len(held)
    for route in held:
        route.fulfill(json={"available": True, "reason": None})
    terminal.settled(other)
    assert not page.is_visible("#read-btn")


def test_a_server_without_the_routes_shows_no_button(
    browser, server, tts, tmux_env, tmp_path
):
    """The live page gets new files before its server restarts. The route is
    missing from the page's first question on."""
    opened = Page(browser, server)
    page = opened.page
    page.route(
        re.compile("/api/voice/readable"),
        lambda route: route.fulfill(status=404, json={"detail": "Not Found"}),
    )
    try:
        open_terminal(page, server)
        made = Agent(tmux_env, page, tmp_path)
        _switch(page, made.target)
        made.begins()
        made.ends("An answer.")
        # There is an answer: only the missing route hides the button.
        real = page.request.get(
            f"{server}/api/voice/readable", params={"target": made.target}
        )
        assert real.json()["available"] is True
        opened.settled(made.target, "done")
        assert {a["status"] for a in opened.spy("asks")} == {404}
        assert not page.is_visible("#read-btn")
    finally:
        opened.ctx.close()


def test_dictation_stops_the_reading_before_the_mic(terminal, agent, tts):
    page = terminal.page
    _answered(agent, terminal, 9)
    terminal.tap()
    terminal.look("reading")
    page.click("#mic-btn")
    page.wait_for_selector("#mic-btn.recording", timeout=10000)
    assert terminal.spy("mic") == [
        {"session": "auto", "reading": "idle", "contexts": "closed"}
    ]
    terminal.assert_over()

    # No reading while it records.
    asked = len(terminal.asked)
    terminal.tap()
    page.wait_for_selector("#nt-notice", state="visible")
    assert "dictation" in page.inner_text("#nt-notice")
    assert page.evaluate("() => window.MerlinRead.look()") == "idle"
    assert len(terminal.asked) == asked
    page.click("#mic-btn")
    page.wait_for_selector("#mic-btn:not(.recording):not(.uploading)", timeout=15000)
    terminal.tap()
    terminal.look("reading")


@pytest.mark.parametrize("view", ["full", "dock"])
def test_voice_mode_stops_the_reading_and_hides_the_button(terminal, agent, tts, view):
    page = terminal.page
    page.evaluate("v => localStorage.setItem('voice-view', v)", view)
    _answered(agent, terminal, 9)
    terminal.tap()
    terminal.look("reading")
    page.click("#voice-btn")
    page.wait_for_selector("#voice-console:not([hidden])", timeout=5000)
    page.wait_for_function("() => window.__spy.mic.length > 0", timeout=10000)
    at_mic = terminal.spy("mic")[0]
    assert at_mic["session"] == "play-and-record" and at_mic["reading"] == "idle"
    assert terminal.spy("contexts[0].state") == "closed"
    assert not page.is_visible("#read-btn")
    # The reading's end does not take the audio session from the console.
    assert page.evaluate("() => navigator.audioSession.type") == "play-and-record"
    page.wait_for_function(
        "() => ['listen', 'tx'].includes(window.MerlinVoice.mode())", timeout=60000
    )
    page.click("#voice-console [data-act=exit]")
    terminal.shown()


def test_an_error_of_the_voice_server_says_its_sentence(terminal, agent, tts):
    page = terminal.page
    _answered(agent, terminal, 3)
    tts.failures[:] = [401] * 3
    terminal.tap()
    page.wait_for_selector("#nt-notice", state="visible", timeout=15000)
    assert "The voice server refused the key (401)" in page.inner_text("#nt-notice")
    terminal.assert_over()
    assert terminal.asked == [0, 0, 0]
    assert page.is_visible("#read-btn")


def test_a_piece_that_fails_once_is_heard_at_its_place(terminal, agent, tts):
    _answered(agent, terminal, 3)
    tts.failures[:] = [500]
    terminal.tap()
    terminal.look("reading")
    terminal.assert_over()
    assert terminal.asked == [0, 0, 1, 2]
    assert [round(s["duration"], 2) for s in terminal.spy("starts")] == [
        0.51,
        0.52,
        0.53,
    ]
    assert terminal.page.is_hidden("#nt-notice")


def test_a_sound_that_froze_goes_on_or_stops(terminal, agent, tts):
    page = terminal.page
    _answered(agent, terminal, 9)
    # Frozen, and it comes back: the reading goes on.
    terminal.tap()
    terminal.look("reading")
    page.evaluate("() => window.__spy.contexts[0].suspend()")
    page.wait_for_function(
        "() => window.__spy.contexts[0].state === 'running'", timeout=5000
    )
    _pump(page, lambda: len(tts.inputs) >= 5, "the reading did not go on")

    # Frozen for good: it ends, with the reason, rather than read in silence.
    page.evaluate(
        """() => {
            const ctx = window.__spy.contexts[0];
            ctx.resume = () => Promise.reject(new Error("interrupted"));
            ctx.suspend();
        }"""
    )
    page.wait_for_selector("#nt-notice", state="visible", timeout=15000)
    assert "cut off" in page.inner_text("#nt-notice")
    terminal.assert_over()


@pytest.mark.parametrize("standalone", [False, True], ids=["tab", "standalone"])
def test_the_bar_fits_a_phone_with_the_button(
    browser, server, tts, tmux_env, tmp_path, standalone
):
    phone = Page(
        browser,
        server,
        viewport={"width": 375, "height": 667},
        has_touch=True,
        is_mobile=True,
    )
    page = phone.page
    try:
        open_terminal(page, server)
        made = Agent(tmux_env, page, tmp_path)
        _switch(page, made.target)
        _answered(made, phone, 3)
        if standalone:
            # Chromium cannot emulate display-mode: the page's own rules for
            # it, switched on in place.
            padding = page.evaluate(
                """() => {
                    for (const sheet of document.styleSheets) {
                        for (const rule of sheet.cssRules) {
                            if (rule.media && rule.media.mediaText === '(display-mode: standalone)') {
                                rule.media.mediaText = 'all';
                            }
                        }
                    }
                    const bar = document.getElementById('terminal-status');
                    return getComputedStyle(bar).paddingBottom;
                }"""
            )
            assert padding == "38px"
        names = [
            "status-menu",
            "mic-lang",
            "auto-enter-btn",
            "mic-btn",
            "voice-btn",
            "read-btn",
            "toolbar-toggle",
            "notif-btn",
            "sessions-btn",
        ]
        boxes = page.evaluate(
            """names => names.map(id => {
                const el = document.getElementById(id);
                const r = el.getBoundingClientRect();
                const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
                return { id, left: r.left, right: r.right, width: r.width,
                         height: r.height, hit: !!hit && el.contains(hit) };
            })""",
            names,
        )
        right = 0
        for box in boxes:
            assert box["left"] >= right and box["right"] <= 375, box
            assert box["width"] >= 22 and box["height"] >= 24 and box["hit"], box
            right = box["right"]
        # Same size idle, loading and reading: nothing moves under the thumb.
        width = boxes[names.index("read-btn")]["width"]
        page.tap("#read-btn")
        phone.look("reading")
        assert page.locator("#read-btn").bounding_box()["width"] == width
        page.tap("#read-btn")
        phone.assert_over()
    finally:
        phone.ctx.close()
