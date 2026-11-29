/* Tests for the pure parts of the export host (export/static/export.js):
   the manifest guard of an exported page resolves every reference against
   the manifest and the page's aliases, and cuts anything else. */

const test = require('node:test');
const assert = require('node:assert/strict');

const X = require('../../export/static/export.js');

// A page at docs/guide/a.md, written as docs/guide/a.html.
const files = {
    'docs/guide/a.md': 'docs/guide/a.html',
    'docs/guide/b.md': 'docs/guide/b.html',
    'docs/guide/img/i.png': 'docs/guide/img/i.png',
    'docs/ref/c.md': 'docs/ref/c.html',
    'docs/my file é.md': 'docs/my file é.html',
    '_posts/p.md': 'x_posts/p.html',
    'top.png': 'top.png',
    'd.mmd': 'd.mmd',
};
const ctx = {
    files,
    aliases: { '/home/u/repo/docs/ref/c.md': 'docs/ref/c.md', '~/repo/top.png': 'top.png' },
    sitePath: 'docs/guide/a.md',
    output: 'docs/guide/a.html',
};

const url = (ref, kind = 'link') => {
    const r = X.resolveRef(ref, kind, ctx);
    if (r === null) return null;
    return r.pass ? 'PASS' : r.url;
};

test('external links, mail and pure anchors pass as written', () => {
    assert.equal(url('https://example.com/x.md'), 'PASS');
    assert.equal(url('HTTP://example.com'), 'PASS');
    assert.equal(url('mailto:a@example.com'), 'PASS');
    assert.equal(url('#section'), 'PASS');
    assert.equal(url(''), 'PASS');
    assert.equal(url('data:image/png;base64,AAA', 'load'), 'PASS');
    assert.equal(url('https://example.com/i.png', 'load'), 'PASS');
});

test('other schemes, protocol-relative and data: links are cut', () => {
    assert.equal(url('javascript:alert(1)'), null);
    assert.equal(url('file:///etc/passwd'), null);
    assert.equal(url('//evil.example/x'), null);
    assert.equal(url('data:text/html,hi'), null);
    assert.equal(url('mailto:a@example.com', 'load'), null);
});

test('relative references resolve against the page source directory', () => {
    assert.equal(url('b.md'), 'b.html');
    assert.equal(url('./b.md'), 'b.html');
    assert.equal(url('img/i.png', 'load'), 'img/i.png');
    assert.equal(url('../ref/c.md'), '../ref/c.html');
    assert.equal(url('../../top.png', 'load'), '../../top.png');
    assert.equal(url('../../_posts/p.md'), '../../x_posts/p.html');
    assert.equal(url('a.md'), 'a.html');
});

test('a fragment is kept, a query is dropped', () => {
    assert.equal(url('b.md#part-2'), 'b.html#part-2');
    assert.equal(url('b.md?raw=1#x'), 'b.html#x');
    assert.equal(url('b.md?raw=1'), 'b.html');
});

test('percent-encoding is decoded for the lookup and re-encoded in the URL', () => {
    assert.equal(url('../my%20file%20%C3%A9.md'), '../my%20file%20%C3%A9.html');
    assert.equal(url('../my file é.md'), '../my%20file%20%C3%A9.html');
    assert.equal(url('%62.md'), 'b.html');
    // A malformed sequence does not throw: it stays and misses the manifest.
    assert.equal(url('b%zz.md'), null);
    assert.equal(X.decodeLenient('a%20%zz%C3%A9'), 'a %zzé');
});

test('a target outside the manifest is cut', () => {
    assert.equal(url('secret.md'), null);
    assert.equal(url('img/other.png', 'load'), null);
    assert.equal(url('../guide'), null);
});

test('a .. past the site root is cut, never clamped onto a manifest key', () => {
    // Clamped at the root, this would have reached top.png.
    assert.equal(url('../../../top.png', 'load'), null);
    assert.equal(url('../../../../../top.png', 'load'), null);
    assert.equal(url('..%2F..%2F..%2Ftop.png', 'load'), null);
    assert.equal(X.joinSitePath('a', '../../x'), null);
    assert.equal(X.joinSitePath('a/b', '../x'), 'a/x');
    assert.equal(X.joinSitePath('', '.'), null);
});

test('absolute and ~ targets go through the aliases only', () => {
    assert.equal(url('/home/u/repo/docs/ref/c.md#top'), '../ref/c.html#top');
    assert.equal(url('~/repo/top.png', 'load'), '../../top.png');
    assert.equal(url('/home/u/repo/docs/guide/b.md'), null);
    assert.equal(url('/docs/guide/b.md'), null);
    assert.equal(url('~/other.md'), null);
});

test('relative URLs between outputs, encoded per segment', () => {
    assert.equal(X.relativeUrl('a.html', 'b.html'), 'b.html');
    assert.equal(X.relativeUrl('a.html', 'x/y/b.html'), 'x/y/b.html');
    assert.equal(X.relativeUrl('x/y/a.html', 'b.html'), '../../b.html');
    assert.equal(X.relativeUrl('x/y/a.html', 'x/z/b c.html'), '../z/b%20c.html');
    assert.equal(X.relativeUrl('x/a.html', 'x/a.html'), 'a.html');
    assert.equal(X.relativeUrl('x/a.html', 'x#/q?.html'), '../x%23/q%3F.html');
});

test('the assets directory as seen from a page', () => {
    assert.equal(X.assetsUrl('a.html'), 'merlin-assets/');
    assert.equal(X.assetsUrl('x/y/a.html'), '../../merlin-assets/');
});

test('a srcset keeps only the candidates in the manifest', () => {
    assert.equal(X.guardSrcset('img/i.png 1x, secret.png 2x', ctx), 'img/i.png 1x');
    assert.equal(X.guardSrcset('secret.png, ../../../top.png 2x', ctx), null);
    assert.equal(X.guardSrcset('https://e.com/a.png 100w', ctx), 'https://e.com/a.png 100w');
});

test('CSS that can load something is recognised, plain CSS is not', () => {
    assert.ok(X.cssCanLoad('background: url(x.png)'));
    assert.ok(X.cssCanLoad('background:URL ( "x.png" )'));
    assert.ok(X.cssCanLoad('background: u\\72 l(x.png)'));
    assert.ok(X.cssCanLoad('background-image: image-set("x.png" 1x)'));
    assert.ok(X.cssCanLoad('@import "x.css";'));
    assert.ok(!X.cssCanLoad('color: rgb(1, 2, 3); border: 1px solid red'));
});

test('a presentation attribute may point only into the page', () => {
    assert.ok(!X.attrLoadsUrl('url(#arrowhead)'));
    assert.ok(!X.attrLoadsUrl("url( '#g' )"));
    assert.ok(X.attrLoadsUrl('url(other.svg#g)'));
    assert.ok(X.attrLoadsUrl('u\\72 l(other.svg)'));
    assert.ok(!X.attrLoadsUrl('red'));
});

test('the host maps images, .mmd images and links through the guard', async () => {
    const page = { path: 'docs/guide/a.md', output: 'docs/guide/a.html', aliases: {}, mmd: { 'd.mmd': 'graph LR' } };
    const host = X.makeHost(page, files);
    assert.equal(host.mermaidUrl, '../../merlin-assets/mermaid.min.js');
    assert.deepEqual(host.resolveImage('img/i.png'), { url: 'img/i.png', mmd: null });
    assert.deepEqual(host.resolveImage('../../d.mmd'), { url: '../../d.mmd', mmd: 'd.mmd' });
    assert.equal(host.resolveImage('secret.png'), null);
    assert.deepEqual(host.resolveLink('b.md#x'), { href: 'b.html#x', internal: null });
    assert.equal(host.resolveLink('secret.md'), null);
    assert.equal(await host.mermaidSource({ mmd: 'd.mmd' }), 'graph LR');
    assert.equal(await host.mermaidSource({ mmd: 'other.mmd' }), null);
    assert.equal(await host.mermaidSource({ mmd: '__proto__' }), null);
});

test('a reference is read as a URL parser reads it, not as String.trim()', () => {
    // C0 controls and spaces at the ends, tabs and newlines anywhere: stripped.
    assert.equal(url(' #x'), 'PASS');
    assert.equal(url('\t https://e.example/x\n', 'load'), 'PASS');
    assert.equal(url(' b.md '), 'b.html');
    assert.equal(url('b\n.md'), 'b.html');
    // U+00A0 and U+FEFF are not stripped by a browser: read as a relative
    // path that is in no manifest, so cut.
    assert.equal(url(' #x'), null);
    assert.equal(url('﻿https://e.example/x', 'load'), null);
    assert.equal(url(' '), null);
    assert.equal(X.urlStrip('\u0000 a\tb \u001f'), 'ab');
});

test('the presentation attribute check is the CSS one, url(#id) allowed', () => {
    assert.ok(X.attrLoadsUrl('image-set("secret.png" 1x)'));
    assert.ok(X.attrLoadsUrl('image("secret.png")'));
    assert.ok(X.attrLoadsUrl('cross-fade(url(a.png), url(b.png))'));
    assert.ok(!X.attrLoadsUrl('url(#marker) none'));
    assert.ok(!X.cssCanLoad('.edge { marker-end: url(#arrowhead); stroke: #333 }'));
    assert.ok(X.cssCanLoad('.edge { marker-end: url(#a); background: url(x.png) }'));
});

test('an SVG animation of a URL attribute is recognised', () => {
    const el = (localName, attributeName) => ({
        localName,
        getAttribute: (n) => (n === 'attributeName' ? attributeName : null),
    });
    assert.ok(X.animatesUrl(el('set', 'href')));
    assert.ok(X.animatesUrl(el('animate', ' xlink:HREF ')));
    assert.ok(X.animatesUrl(el('animateMotion', 'src')));
    assert.ok(!X.animatesUrl(el('animate', 'opacity')));
    assert.ok(!X.animatesUrl(el('a', 'href')));
});

test('href links on <a> and <area>, loads on any other element', () => {
    const el = (localName) => ({ localName });
    assert.equal(X.attributeKind(el('a'), 'href'), 'link');
    assert.equal(X.attributeKind(el('AREA'), 'href'), 'link');
    assert.equal(X.attributeKind(el('image'), 'href'), 'load');
    assert.equal(X.attributeKind(el('use'), 'href'), 'load');
    assert.equal(X.attributeKind(el('form'), 'action'), 'link');
    assert.equal(X.attributeKind(el('video'), 'poster'), 'load');
    assert.equal(X.attributeKind(el('rect'), 'fill'), null);
    // So a data: image passes on an <image>, not on a link.
    assert.equal(url('data:image/png;base64,AAA', 'load'), 'PASS');
    assert.equal(url('data:image/png;base64,AAA', 'link'), null);
});
