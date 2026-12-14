/*
 * The Read button of the terminal's status bar: one tap reads the last answer
 * of the window's agent aloud, another stops. Not voice mode: no console, no
 * microphone, nothing sent to the agent. See docs/dev/voice-mode.md.
 *
 * The page pulls: POST /api/voice/read takes the answer and says how many
 * pieces it has, then each piece is downloaded (and synthesized) in order, a
 * little ahead of what plays. voice-read-core.js decides which and when.
 *
 * One reading per page, `cur`, whatever window is shown. Everything a reading
 * holds (audio context, request, screen lock, timers) hangs on it and goes in
 * end(), the one way out; work that completes later finds `cur` changed and
 * does nothing.
 */

// After the terminal page built MerlinTerminal, like the voice console.
function initVoiceRead() {
    "use strict";

    const Core = typeof MerlinReadCore !== "undefined" ? MerlinReadCore : null;
    const T = window.MerlinTerminal;
    const btn = document.getElementById("read-btn");
    if (!Core || !T || !btn) return;

    const micLang = document.getElementById("mic-lang");
    const LABELS = {
        idle: "Read the last answer aloud",
        loading: "Stop reading (loading the voice)",
        reading: "Stop reading",
    };
    const UNREACHABLE = "Merlin is unreachable";
    const READ_TIMEOUT_MS = 20000;
    // Longer than the server gives the voice service (tts.DEADLINE).
    const PIECE_TIMEOUT_MS = 40000;
    const WATCH_MS = 500;
    const STUCK_MS = 5000;

    let cur = null;
    let readable = { target: "", yes: false };   // what the server said of the shown window
    let asks = 0;
    let windows = [];      // the last windows frame
    let shownState = "";   // the agent state readable was asked for

    // -- the button -----------------------------------------------------------

    function render() {
        const look = cur ? Core.look(cur.model) : "idle";
        btn.hidden = !cur && !(readable.yes && readable.target === T.currentTarget());
        btn.dataset.look = look;
        btn.title = LABELS[look];
        btn.setAttribute("aria-label", LABELS[look]);
    }

    /** Ask whether the shown window has an answer to read. Only the latest
     *  question counts, and anything but a yes hides the button. */
    async function refresh() {
        const ask = ++asks;
        const t = T.currentTarget();
        if (readable.target !== t) readable = { target: t, yes: false };
        render();
        if (!t) return;
        let yes = false;
        try {
            const res = await fetch("/api/voice/readable?target=" + encodeURIComponent(t), { cache: "no-store" });
            yes = res.ok && (await res.json()).available === true;
        } catch (_) { /* unreachable: hidden until the socket is back */ }
        if (ask !== asks) return;
        readable.yes = yes;
        render();
    }

    function stateNow() {
        const shown = windows.find(function (w) { return w.id === T.currentWindow(); });
        return shown ? shown.state : "";
    }

    document.addEventListener("merlin:terminal-window", function () {
        shownState = stateNow();
        refresh();
    });
    document.addEventListener("merlin:terminal-windows", function (e) {
        windows = e.detail.windows;
        if (stateNow() === shownState) return;
        shownState = stateNow();
        refresh();
    });
    document.addEventListener("merlin:terminal-socket", refresh);

    // -- one reading -----------------------------------------------------------

    /** Safari's silent switch mutes Web Audio unless the page says playback,
     *  and Safari refuses the microphone to a page that still says it. */
    function audioSession(from, to) {
        const s = navigator.audioSession;
        if (!s || (from && s.type !== from)) return;
        try { s.type = to; } catch (_) { /* not settable */ }
    }

    /** In the tap, before any await: the tap is what unlocks the sound. */
    function start() {
        const t = T.currentTarget();
        if (!t || (window.MerlinVoice && window.MerlinVoice.mode() !== "off")) return;
        if (T.dictating()) { T.notice("Stop the dictation first, then read the answer"); return; }
        audioSession("", "playback");
        let ctx;
        try {
            ctx = new (window.AudioContext || window.webkitAudioContext)();
        } catch (_) {
            audioSession("playback", "auto");
            T.notice("This browser cannot play audio");
            return;
        }
        const r = {
            ctx: ctx, model: Core.create(), id: "", playing: [], endAt: 0,
            request: null, retry: null, lock: null, watch: null,
        };
        cur = r;
        wake(r);
        r.watch = setInterval(function () { watch(r); }, WATCH_MS);
        render();
        take(r, t);
    }

    /** Every end of a reading: the last piece, a stop, the microphone, an error. */
    function end(message) {
        const r = cur;
        if (!r) return;
        cur = null;
        clearInterval(r.watch);
        clearTimeout(r.retry);
        if (r.request) r.request.abort();
        r.playing.forEach(function (p) { try { p.src.stop(); } catch (_) { /* over */ } });
        try { r.ctx.close().catch(function () {}); } catch (_) { /* closed */ }
        audioSession("playback", "auto");
        if (r.lock) r.lock.release().catch(function () {});
        render();
        if (message) T.notice("Reading stopped: " + message);
    }

    /** The reading's one request in flight: {ok, status, body, error}, status 0
     *  when it could not be made, took too long or was stopped. */
    async function request(r, url, options, ms, binary) {
        const ctl = new AbortController();
        const timer = setTimeout(function () { ctl.abort(); }, ms);
        r.request = ctl;
        try {
            const res = await fetch(url, Object.assign({ signal: ctl.signal, cache: "no-store" }, options));
            if (res.ok) return { ok: true, status: res.status, body: await (binary ? res.arrayBuffer() : res.json()) };
            const said = await res.json().catch(function () { return {}; });
            return { ok: false, status: res.status, error: said.error };
        } catch (_) {
            return { ok: false, status: 0, error: UNREACHABLE };
        } finally {
            clearTimeout(timer);
        }
    }

    async function take(r, t) {
        const res = await request(r, "/api/voice/read", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ target: t, lang: micLang ? micLang.value : "en" }),
        }, READ_TIMEOUT_MS);
        if (cur !== r) return;
        if (!res.ok) {
            end(res.error || "The answer could not be read");
            refresh();   // the window changed since the button was shown
            return;
        }
        r.id = res.body.id;
        r.model.pieces = res.body.pieces;
        pump(r);
    }

    async function pump(r) {
        const index = Core.next(r.model);
        if (index < 0) return;
        Core.fetching(r.model);
        const res = await request(r, "/api/voice/read/" + r.id + "/" + index, {}, PIECE_TIMEOUT_MS, true);
        if (cur !== r) return;
        const buffer = res.ok ? await decode(r.ctx, res.body) : null;
        if (cur !== r) return;
        if (buffer) {
            Core.fetched(r.model);
            play(r, buffer);
            render();
            pump(r);
            return;
        }
        const wait = Core.failed(r.model, res.status >= 400 && res.status < 500);
        if (wait < 0) { end(res.error || "Part of the answer could not be played"); return; }
        r.retry = setTimeout(function () { Core.retry(r.model); pump(r); }, wait);
    }

    function decode(ctx, data) {
        return new Promise(function (resolve) {
            const fail = function () { resolve(null); };
            try {
                const p = ctx.decodeAudioData(data, resolve, fail);
                if (p && p.catch) p.catch(fail);
            } catch (_) { fail(); }
        });
    }

    /** Right after the piece before it, on the context's own clock: no gap. */
    function play(r, buffer) {
        const src = r.ctx.createBufferSource();
        src.buffer = buffer;
        src.connect(r.ctx.destination);
        const at = Math.max(r.ctx.currentTime + 0.02, r.endAt);
        r.endAt = at + buffer.duration;
        r.playing.push({ src: src, due: r.endAt });
        src.onended = function () {
            if (cur !== r) return;
            r.playing.shift();
            Core.ended(r.model);
            if (Core.done(r.model)) { end(); return; }
            render();
            pump(r);
        };
        src.start(at);
    }

    // -- the phone ---------------------------------------------------------------

    /** Keep the sound and the screen on: at the start, and back on the page
     *  after a lock or another app. */
    async function wake(r) {
        if (r.ctx.state !== "running") r.ctx.resume().catch(function () {});
        if (!navigator.wakeLock || r.lock || document.hidden) return;
        try {
            const lock = await navigator.wakeLock.request("screen");
            if (cur !== r || r.lock) { lock.release().catch(function () {}); return; }
            r.lock = lock;
            lock.addEventListener("release", function () { if (r.lock === lock) r.lock = null; });
        } catch (_) { /* refused (battery saver): the screen may sleep */ }
    }

    /** A context iOS froze may never play again: wake it, and after a while
     *  stop rather than show a reading in silence. */
    function watch(r) {
        if (document.hidden) return;
        const due = r.playing.length ? r.playing[0].due : null;
        const stuck = Core.stuckFor(r.model, Date.now(), r.ctx.currentTime, due);
        if (stuck >= STUCK_MS) end("the sound was cut off");
        else if (stuck) wake(r);
    }

    document.addEventListener("visibilitychange", function () {
        if (cur && !document.hidden) wake(cur);
    });

    // The keys stay where they are: in the terminal.
    btn.addEventListener("mousedown", function (e) { e.preventDefault(); });
    btn.addEventListener("click", function () { if (cur) end(); else start(); });

    window.MerlinRead = {
        // The microphone wins: dictation and the voice console call this
        // before they ask for it.
        stop: function () { end(); },
        look: function () { return cur ? Core.look(cur.model) : "idle"; },
    };
    render();
}

if (window.MerlinTerminal) initVoiceRead();
else document.addEventListener("DOMContentLoaded", initVoiceRead);
