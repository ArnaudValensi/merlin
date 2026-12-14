/*
 * Reading the last answer aloud, the parts without the DOM, shared by the page
 * (voice-read.js) and node's test runner (tests/js/voice-read-core.test.js):
 * which piece to download now, when to try one again, what the button shows,
 * and whether the sound is stuck.
 *
 * The pieces come in order by construction: one download at a time, each
 * scheduled after the one before. The server synthesizes a piece when it is
 * asked for, so the window of downloads is also what a stop leaves unpaid.
 */

const MerlinReadCore = (function () {
    "use strict";

    // Pieces downloaded ahead of the one that plays (or is about to).
    const AHEAD = 2;
    // A piece whose download failed is tried again after these waits.
    const RETRY_MS = [700, 2000];
    // Silence counted per look at the clock, at most: a phone that slept
    // between two looks was not silent all that time.
    const TICK_MAX_MS = 1000;
    // How late a piece may end, in seconds, before its sound is called stuck.
    const LATE_S = 1;

    /** ``pieces``: how many, 0 until the server said. */
    function create() {
        return {
            pieces: 0, fetched: 0, ended: 0, busy: false, failures: 0,
            clock: -1, seenAt: null, silent: 0,
        };
    }

    /** The piece to download now, or -1. */
    function next(m) {
        if (m.busy || m.fetched >= m.pieces) return -1;
        return m.fetched <= m.ended + AHEAD ? m.fetched : -1;
    }

    function fetching(m) { m.busy = true; }

    function fetched(m) {
        m.busy = false;
        m.failures = 0;
        m.fetched++;
    }

    /** The download failed. How long to wait before ``retry``, in ms, or -1 to
     *  give up: refused for good, or tried enough. */
    function failed(m, refused) {
        const wait = refused ? undefined : RETRY_MS[m.failures];
        m.failures++;
        return wait === undefined ? -1 : wait;
    }

    function retry(m) { m.busy = false; }

    function ended(m) { m.ended++; }

    function done(m) { return m.pieces > 0 && m.ended >= m.pieces; }

    /** loading while nothing is there to be heard, reading otherwise. */
    function look(m) { return m.ended < m.fetched ? "reading" : "loading"; }

    /** How long, in ms, the sound has been stuck. ``now`` in ms; ``clock``, the
     *  audio context's time, and ``due``, when the oldest piece not over yet
     *  ends on it (null when none is there), in seconds. The sound moves when
     *  the clock does and no piece is overdue. */
    function stuckFor(m, now, clock, due) {
        const since = m.seenAt === null ? 0 : Math.min(now - m.seenAt, TICK_MAX_MS);
        const moving = due === null || (clock !== m.clock && clock <= due + LATE_S);
        m.silent = moving ? 0 : m.silent + since;
        m.seenAt = now;
        m.clock = clock;
        return m.silent;
    }

    return {
        AHEAD: AHEAD, RETRY_MS: RETRY_MS,
        create: create, next: next, fetching: fetching, fetched: fetched, failed: failed,
        retry: retry, ended: ended, done: done, look: look, stuckFor: stuckFor,
    };
})();

if (typeof module !== "undefined") module.exports = MerlinReadCore;
