/* Tests for the pure parts of the shared markdown renderer
   (files/static/markdown-render.js): the Files page and the exported pages. */

const test = require('node:test');
const assert = require('node:assert/strict');

// The renderer configures the global marked, as the browser loads it.
globalThis.marked = require('../../static/vendor/marked.min.js');
const MD = require('../../files/static/markdown-render.js');

test('classifies hrefs: anchors, external, everything else local', () => {
    assert.equal(MD.classifyHref('#section'), 'anchor');
    assert.equal(MD.classifyHref('#'), 'anchor');
    assert.equal(MD.classifyHref('https://example.com/a.md'), 'external');
    assert.equal(MD.classifyHref('http://example.com'), 'external');
    assert.equal(MD.classifyHref('mailto:a@example.com'), 'external');
    assert.equal(MD.classifyHref('other.md'), 'local');
    assert.equal(MD.classifyHref('../docs/a.md#x'), 'local');
    assert.equal(MD.classifyHref('/abs/path.md'), 'local');
    assert.equal(MD.classifyHref('javascript:alert(1)'), 'local');
});

test('classifies image sources: http(s) and data: stay, the rest is local', () => {
    assert.equal(MD.classifySrc('https://example.com/a.png'), 'external');
    assert.equal(MD.classifySrc('http://example.com/a.png'), 'external');
    assert.equal(MD.classifySrc('data:image/png;base64,AAAA'), 'external');
    assert.equal(MD.classifySrc('img/a.png'), 'local');
    assert.equal(MD.classifySrc('diagram.mmd'), 'local');
    assert.equal(MD.classifySrc('/abs/a.png'), 'local');
});

test('resolves relative paths against a directory, . and .. collapsed', () => {
    assert.equal(MD.resolvePath('/home/u/docs', 'a.md'), '/home/u/docs/a.md');
    assert.equal(MD.resolvePath('/home/u/docs', './img/a.png'), '/home/u/docs/img/a.png');
    assert.equal(MD.resolvePath('/home/u/docs', '../README.md'), '/home/u/README.md');
    assert.equal(MD.resolvePath('/home/u/docs', 'a/./b/../c.md'), '/home/u/docs/a/c.md');
    assert.equal(MD.resolvePath('/', 'a.md'), '/a.md');
    assert.equal(MD.resolvePath('/a', '../../../x.md'), '/x.md');
    assert.equal(MD.resolvePath('/home/u/docs', '/etc/x.md'), '/etc/x.md');
});

test('dirname of a file path, the root for a top-level file', () => {
    assert.equal(MD.dirname('/home/u/docs/a.md'), '/home/u/docs');
    assert.equal(MD.dirname('/a.md'), '/');
    assert.equal(MD.dirname('docs/a.md'), 'docs');
});

test('recognises markdown and mermaid files, case-insensitively', () => {
    assert.equal(MD.isMarkdown('README.md'), true);
    assert.equal(MD.isMarkdown('notes.MARKDOWN'), true);
    assert.equal(MD.isMarkdown('a.mdx'), false);
    assert.equal(MD.isMarkdown('a.txt'), false);
    assert.equal(MD.isMermaidFile('flow.mmd'), true);
    assert.equal(MD.isMermaidFile('flow.MMD'), true);
    assert.equal(MD.isMermaidFile('flow.md'), false);
});

test('heading ids: lowercase, punctuation dropped, spaces to single dashes', () => {
    assert.equal(MD.headingId('Test Heading'), 'test-heading');
    assert.equal(MD.headingId('What is `merlin`?'), 'what-is-merlin');
    assert.equal(MD.headingId('  A -- B  '), 'a-b');
    assert.equal(MD.headingId('Déjà vu'), 'dj-vu');
    assert.equal(MD.headingId('snake_case stays'), 'snake_case-stays');
});

test('the marked configuration: GFM, no breaks, headings carry their id', () => {
    MD.configureMarked();
    MD.configureMarked(); // idempotent: the renderer is installed once
    const html = marked.parse('# Test Heading\n\n## Code **Block**\n\nline one\nline two\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n- [x] done\n');
    assert.match(html, /<h1 id="test-heading">Test Heading<\/h1>/);
    assert.match(html, /<h2 id="code-block">Code <strong>Block<\/strong><\/h2>/);
    assert.match(html, /<p>line one\nline two<\/p>/);
    assert.match(html, /<table>/);
    assert.match(html, /<input checked="" disabled="" type="checkbox">/);
});
