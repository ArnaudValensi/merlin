/* Tests for the pure parts of the image viewer of the shared markdown
   renderer (MerlinMarkdown.viewer in files/static/markdown-render.js): what
   opens, the clamped navigation, and the history bookkeeping behind
   consumePopstate. */

const test = require('node:test');
const assert = require('node:assert/strict');

const V = require('../../files/static/markdown-render.js').viewer;

const image = (extra = {}) => ({
    kind: 'image', inLink: false, complete: true, naturalWidth: 800, naturalHeight: 600, ...extra,
});

test('a loaded image and a diagram open', () => {
    assert.equal(V.isViewable(image()), true);
    assert.equal(V.isViewable({ kind: 'diagram', inLink: false }), true);
});

test('an image or a diagram inside a link follows the link', () => {
    assert.equal(V.isViewable(image({ inLink: true })), false);
    assert.equal(V.isViewable({ kind: 'diagram', inLink: true }), false);
});

test('a cut image, a mermaid error block and anything else never open', () => {
    assert.equal(V.isViewable({ kind: 'cut' }), false);
    assert.equal(V.isViewable({ kind: 'error' }), false);
    assert.equal(V.isViewable({ kind: 'other' }), false);
    assert.equal(V.isViewable(null), false);
});

test('a failed image does not open, one still loading does', () => {
    assert.equal(V.isViewable(image({ complete: true, naturalWidth: 0, naturalHeight: 0 })), false);
    assert.equal(V.isViewable(image({ complete: false, naturalWidth: 0, naturalHeight: 0 })), true);
});

test('an icon under 48 px both ways does not open, one large side is enough', () => {
    assert.equal(V.isViewable(image({ naturalWidth: 16, naturalHeight: 16 })), false);
    assert.equal(V.isViewable(image({ naturalWidth: 47, naturalHeight: 47 })), false);
    assert.equal(V.isViewable(image({ naturalWidth: 48, naturalHeight: 16 })), true);
    assert.equal(V.isViewable(image({ naturalWidth: 20, naturalHeight: 300 })), true);
});

test('previous and next stop at the ends, no wrap-around', () => {
    assert.equal(V.stepIndex(0, -1, 5), 0);
    assert.equal(V.stepIndex(0, 1, 5), 1);
    assert.equal(V.stepIndex(3, 1, 5), 4);
    assert.equal(V.stepIndex(4, 1, 5), 4);
    assert.equal(V.stepIndex(0, 1, 1), 0);
    assert.equal(V.stepIndex(0, 1, 0), -1);
});

// The sequence, on a minimal DOM: what describe() and sequence() read.
function fakeEl({ tag = 'img', cls = [], src = 'a.png', alt = '', link = false, inDiagram = false, size = 800, complete = true }) {
    const classes = new Set(cls);
    const parent = { closest: (sel) => (sel === '.mermaid-diagram' && inDiagram ? {} : null) };
    return {
        localName: tag,
        classList: { contains: (c) => classes.has(c) },
        getAttribute: (name) => ({ src, alt }[name] ?? null),
        closest: (sel) => (sel === 'a[href]' && link ? {} : null),
        parentElement: parent,
        complete,
        naturalWidth: size,
        naturalHeight: size,
    };
}

test('the sequence keeps the eligible items in document order', () => {
    const first = fakeEl({ alt: 'one' });
    const linked = fakeEl({ link: true });
    const icon = fakeEl({ size: 16 });
    const broken = fakeEl({ size: 0 });
    const diagram = fakeEl({ tag: 'div', cls: ['mermaid-diagram'] });
    const label = fakeEl({ inDiagram: true });
    const cut = fakeEl({ tag: 'span', cls: ['export-cut'] });
    const error = fakeEl({ tag: 'pre', cls: ['mermaid-error'] });
    const last = fakeEl({ alt: 'two' });
    const all = [first, linked, icon, broken, diagram, label, cut, error, last];
    const container = { querySelectorAll: () => all };
    assert.deepEqual(V.sequence(container), [first, diagram, last]);
});

// The history bookkeeping. A tiny model of the browser: the viewer pushes one
// entry with the same URL; a back or a forward lands on (state, href).
const HREF = 'http://x/files/doc.md';
const VIEWER = { merlinImageViewer: true };

function opened(book, connected = () => true) {
    V.bookOpened(book, HREF, connected, true);
}

test('the popstate of its own history.back() is consumed', () => {
    const book = V.createBook();
    opened(book);
    assert.equal(V.bookClosedByUi(book, VIEWER), true);
    assert.deepEqual(V.bookPopstate(book, null, HREF), { consume: true, close: false });
});

test('the back gesture closes the viewer and is consumed', () => {
    const book = V.createBook();
    opened(book);
    assert.deepEqual(V.bookPopstate(book, null, HREF), { consume: true, close: true });
    assert.equal(book.open, null);
});

test('a jump to another URL while open closes the viewer and is the host\'s to route', () => {
    const book = V.createBook();
    opened(book);
    assert.deepEqual(V.bookPopstate(book, null, 'http://x/files/other.md'), { consume: false, close: true });
});

test('a forward onto the stale viewer entry is ignored, and so is the back off it', () => {
    const book = V.createBook();
    opened(book);
    V.bookClosedByUi(book, VIEWER);
    V.bookPopstate(book, null, HREF);
    assert.deepEqual(V.bookPopstate(book, VIEWER, HREF), { consume: true, close: false });
    assert.deepEqual(V.bookPopstate(book, null, HREF), { consume: true, close: false });
    // Then an ordinary back to another page is the host's.
    assert.deepEqual(V.bookPopstate(book, null, 'http://x/files/'), { consume: false, close: false });
});

test('a stale viewer entry of a document no longer shown is the host\'s to route', () => {
    const book = V.createBook();
    let shown = true;
    opened(book, () => shown);
    V.bookPopstate(book, null, HREF);
    shown = false;
    assert.deepEqual(V.bookPopstate(book, VIEWER, HREF), { consume: false, close: false });
});

test('closing when the entry is not the viewer\'s does not go back', () => {
    const book = V.createBook();
    V.bookOpened(book, HREF, () => true, false);
    assert.equal(V.bookClosedByUi(book, null), false);
    assert.deepEqual(V.bookPopstate(book, null, 'http://x/files/'), { consume: false, close: false });
});

test('a document navigated away from while open leaves history to the host', () => {
    const book = V.createBook();
    let shown = true;
    opened(book, () => shown);
    shown = false;
    V.bookClosedAway(book);
    assert.equal(book.open, null);
    assert.equal(book.awaitingBack, null);
    assert.deepEqual(V.bookPopstate(book, VIEWER, HREF), { consume: false, close: false });
});

test('an unrelated popstate with no viewer is never consumed', () => {
    const book = V.createBook();
    assert.deepEqual(V.bookPopstate(book, null, HREF), { consume: false, close: false });
    assert.deepEqual(V.bookPopstate(book, { other: 1 }, HREF), { consume: false, close: false });
});

// A stand-in <img> for watchImage and clickedItem: enough DOM for describe().
function fakeImg({ complete, naturalWidth, naturalHeight = naturalWidth, inLink = false }) {
    const classes = new Set();
    const attrs = { src: 'photo.jpg', alt: 'A photo' };
    const listeners = {};
    const img = {
        localName: 'img', complete, naturalWidth, naturalHeight, parentElement: null,
        classList: {
            add: c => classes.add(c), remove: c => classes.delete(c), contains: c => classes.has(c),
        },
        getAttribute: k => (k in attrs ? attrs[k] : null),
        setAttribute: (k, v) => { attrs[k] = String(v); },
        removeAttribute: k => { delete attrs[k]; },
        addEventListener: (type, fn) => { (listeners[type] = listeners[type] || []).push(fn); },
        fire(type) { (listeners[type] || []).forEach(fn => fn()); },
        closest(sel) {
            if (sel === 'a[href]') return inLink ? {} : null;
            if (sel === '.md-viewable') return classes.has('md-viewable') ? img : null;
            if (sel === 'img, .mermaid-diagram') return img;
            return null;
        },
    };
    return img;
}
const inside = { contains: () => true };

test('an image reported complete with no width before its load starts opens once it loads (iOS Safari)', () => {
    const img = fakeImg({ complete: true, naturalWidth: 0 });
    V.watchImage(img);
    assert.equal(img.classList.contains('md-viewable'), false);
    img.complete = true; img.naturalWidth = 1600; img.naturalHeight = 1200;
    img.fire('load');
    assert.equal(img.classList.contains('md-viewable'), true);
    assert.equal(img.getAttribute('role'), 'button');
});

test('an image that loads tiny or fails loses its button role', () => {
    const icon = fakeImg({ complete: false, naturalWidth: 0 });
    V.watchImage(icon);
    assert.equal(icon.classList.contains('md-viewable'), true);
    icon.complete = true; icon.naturalWidth = 16;
    icon.fire('load');
    assert.equal(icon.classList.contains('md-viewable'), false);
    const broken = fakeImg({ complete: false, naturalWidth: 0 });
    V.watchImage(broken);
    broken.complete = true;
    broken.fire('error');
    assert.equal(broken.getAttribute('role'), null);
});

test('a click on a loaded image the render-time marks missed still opens it', () => {
    const img = fakeImg({ complete: true, naturalWidth: 1600 });
    assert.equal(V.clickedItem(inside, img), img);
    assert.equal(img.classList.contains('md-viewable'), true);
    assert.equal(V.clickedItem(inside, fakeImg({ complete: true, naturalWidth: 0 })), null);
    assert.equal(V.clickedItem(inside, fakeImg({ complete: true, naturalWidth: 1600, inLink: true })), null);
    assert.equal(V.clickedItem({ contains: () => false }, img), null);
});
