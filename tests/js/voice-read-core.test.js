/*
 * Tests for voice/static/voice-read-core.js, the pure part of the Read button:
 * the order of the pieces, the window of downloads, the retries, the end, and
 * when the sound is stuck.
 *
 * Run: node --test tests/js/   (also part of `uv run scripts.py validate`)
 */

const test = require("node:test");
const assert = require("node:assert/strict");

const Core = require("../../voice/static/voice-read-core.js");

function reading(pieces) {
    const m = Core.create();
    m.pieces = pieces;
    return m;
}

// Download every piece the window allows, one at a time.
function download(m) {
    const got = [];
    for (let i = Core.next(m); i >= 0; i = Core.next(m)) {
        Core.fetching(m);
        assert.equal(Core.next(m), -1, "one download at a time");
        Core.fetched(m);
        got.push(i);
    }
    return got;
}

test("nothing is asked before the server said how many pieces there are", () => {
    const m = Core.create();
    assert.equal(Core.next(m), -1);
    assert.equal(Core.look(m), "loading");
    assert.equal(Core.done(m), false);
});

test("pieces are downloaded in order, at most two ahead of the one that plays", () => {
    const m = reading(6);
    assert.deepEqual(download(m), [0, 1, 2]);
    Core.ended(m);
    assert.deepEqual(download(m), [3]);
    Core.ended(m);
    Core.ended(m);
    assert.deepEqual(download(m), [4, 5]);
});

test("the reading is over once its last piece ended, not once it is downloaded", () => {
    const m = reading(2);
    download(m);
    Core.ended(m);
    assert.equal(Core.done(m), false);
    Core.ended(m);
    assert.equal(Core.done(m), true);
    assert.equal(Core.next(m), -1);
});

test("loading until there is something to hear, and again when the voice is late", () => {
    const m = reading(2);
    Core.fetching(m);
    assert.equal(Core.look(m), "loading");
    Core.fetched(m);
    assert.equal(Core.look(m), "reading");
    Core.ended(m);
    assert.equal(Core.look(m), "loading");
});

test("a failed piece is tried again at its place, then given up", () => {
    const m = reading(2);
    for (const wait of Core.RETRY_MS) {
        Core.fetching(m);
        assert.equal(Core.failed(m, false), wait);
        assert.equal(Core.next(m), -1, "not before the wait is over");
        Core.retry(m);
        assert.equal(Core.next(m), 0);
    }
    Core.fetching(m);
    assert.equal(Core.failed(m, false), -1);
});

test("a success gives the next piece its retries back; a refusal has none", () => {
    const m = reading(2);
    Core.fetching(m);
    Core.failed(m, false);
    Core.retry(m);
    Core.fetching(m);
    Core.fetched(m);
    Core.fetching(m);
    assert.equal(Core.failed(m, false), Core.RETRY_MS[0]);
    Core.retry(m);
    Core.fetching(m);
    assert.equal(Core.failed(m, true), -1);
});

test("the sound is stuck when its clock stops with a piece to play", () => {
    const m = reading(1);
    assert.equal(Core.stuckFor(m, 0, 0, null), 0);
    assert.equal(Core.stuckFor(m, 500, 0, null), 0, "nothing to play yet");
    assert.equal(Core.stuckFor(m, 1000, 0.5, 10), 0);
    assert.equal(Core.stuckFor(m, 1500, 0.5, 10), 500);
    assert.equal(Core.stuckFor(m, 2000, 0.5, 10), 1000);
    assert.equal(Core.stuckFor(m, 2500, 0.9, 10), 0, "it plays again");
});

test("a piece that never ends is stuck too, though the clock runs", () => {
    const m = reading(1);
    Core.stuckFor(m, 0, 9, 10);
    assert.equal(Core.stuckFor(m, 500, 10.5, 10), 0, "a little late");
    assert.equal(Core.stuckFor(m, 1000, 11.5, 10), 500);
    assert.equal(Core.stuckFor(m, 1500, 12, 10), 1000);
});

test("the time a phone slept between two looks is not silence", () => {
    const m = reading(1);
    Core.stuckFor(m, 0, 1, 10);
    assert.equal(Core.stuckFor(m, 600000, 1, 10), 1000);
});
