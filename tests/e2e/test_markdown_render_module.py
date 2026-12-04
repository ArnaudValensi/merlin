"""The shared markdown renderer (files/static/markdown-render.js) in a real
browser, on its own: no Merlin server, a page served by route interception
from a fake origin with marked and the module, and a host written here.

Covers what node cannot (the DOM): a very long document arrives whole (an
unbounded argument spread once overflowed Chromium's stack), a cut link with
many children keeps them all, a host's null cuts links and images, an
image the host cut or has not resolved yet is never requested, and a
diagram drawn before its font was ever used keeps every label inside its
box (mermaid measures the labels as it draws), and so does a label too long
for one line on a screen scaled by 133 % (the vendored mermaid is patched).
"""

from pathlib import Path

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "http://render.test"

PAGE = """<!doctype html><html><head>
<script src="/marked.min.js"></script>
<script src="/markdown-render.js"></script>
</head><body></body></html>"""

# The page a diagram renders in: the Geist faces declared, none used yet.
DIAGRAM_PAGE = PAGE.replace(
    "<head>", '<head><link rel="stylesheet" href="/geist-fonts.css">'
)

ASSETS = {
    "/": ("text/html", PAGE.encode()),
    "/marked.min.js": (
        "application/javascript",
        (ROOT / "static/vendor/marked.min.js").read_bytes(),
    ),
    "/markdown-render.js": (
        "application/javascript",
        (ROOT / "files/static/markdown-render.js").read_bytes(),
    ),
    "/diagram": ("text/html", DIAGRAM_PAGE.encode()),
    "/geist-fonts.css": (
        "text/css",
        (ROOT / "static/vendor/geist-fonts.css").read_bytes(),
    ),
    "/mermaid.min.js": (
        "application/javascript",
        (ROOT / "static/vendor/mermaid.min.js").read_bytes(),
    ),
    **{
        f"/fonts/{name}": (
            "font/woff2",
            (ROOT / "static/vendor/fonts" / name).read_bytes(),
        )
        for name in ("GeistMono-latin.woff2", "GeistMono-latin-ext.woff2")
    },
    "/ok.png": (
        "image/svg+xml",
        b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"/>',
    ),
}

# A host that keeps `keep*` targets and cuts everything else.
HOST_JS = """
const host = {
    mermaidUrl: '/mermaid.min.js',
    resolveImage: (src) => src.startsWith('keep') ? {url: '/ok.png', mmd: null} : null,
    resolveLink: (href) => href.startsWith('keep') ? {href: '/kept/' + href, internal: null} : null,
    mermaidSource: async () => null,
};
"""


def serve_from(requested: list[str]):
    def serve(route):
        path = route.request.url[len(ORIGIN) :].split("?")[0]
        requested.append(path)
        if path in ASSETS:
            ctype, body = ASSETS[path]
            route.fulfill(status=200, content_type=ctype, body=body)
        else:
            route.fulfill(status=404, body=b"")

    return serve


def open_page(browser, serve, path="/"):
    page = browser.new_page()
    page.route(f"{ORIGIN}/**", serve)
    page.goto(f"{ORIGIN}{path}")
    page.wait_for_function("window.MerlinMarkdown && window.marked")
    return page


# One Playwright for the module: the sync API cannot run inside another.
@pytest.fixture(scope="module")
def playwright():
    with sync_playwright() as p:
        yield p


@pytest.fixture(scope="module", params=["chromium", "firefox"])
def page_factory(request, playwright):
    browser = getattr(playwright, request.param).launch(headless=True)
    requested: list[str] = []
    serve = serve_from(requested)

    def make(path="/"):
        requested.clear()
        return open_page(browser, serve, path)

    yield make, requested
    browser.close()


def test_a_very_long_document_arrives_whole(page_factory):
    make, _ = page_factory
    page = make()
    counts = page.evaluate(
        HOST_JS
        + """(async () => {
            const el = await MerlinMarkdown.render('x\\n\\n'.repeat(70000), host);
            document.body.appendChild(el);
            return [el.className, el.querySelectorAll('p').length,
                    document.querySelectorAll('.markdown-body p').length];
        })()"""
    )
    assert counts == ["markdown-body", 70000, 70000]
    page.close()


def test_a_cut_link_with_many_children_keeps_them_all(page_factory):
    make, _ = page_factory
    page = make()
    counts = page.evaluate(
        HOST_JS
        + """(async () => {
            const md = '<a href="gone.md">' + '<b>y</b> '.repeat(70000) + '</a>';
            const el = await MerlinMarkdown.render(md, host);
            return [el.querySelectorAll('a').length, el.querySelectorAll('b').length];
        })()"""
    )
    assert counts == [0, 70000]
    page.close()


def test_a_null_from_the_host_cuts_links_and_images(page_factory):
    make, _ = page_factory
    page = make()
    html = page.evaluate(
        HOST_JS
        + """(async () => {
            const md = '[kept](keep.md) [gone](gone.md) [ext](https://example.com)\\n\\n'
                + '![alt text](gone.png) ![](gone2.png) ![k](keep.png)';
            const el = await MerlinMarkdown.render(md, host);
            return el.innerHTML;
        })()"""
    )
    assert '<a href="/kept/keep.md">kept</a>' in html
    assert "gone.md" not in html
    assert "</a> gone <a" in html  # the cut link's text stays, unlinked
    assert 'href="https://example.com" target="_blank" rel="noopener"' in html
    assert '<span class="export-cut">alt text</span>' in html
    assert "gone2.png" not in html and "gone.png" not in html
    assert html.count("<img") == 1 and 'src="/ok.png"' in html
    page.close()


def test_no_image_is_requested_before_the_host_resolved_it(page_factory):
    make, requested = page_factory
    page = make()
    page.evaluate(
        HOST_JS
        + """(async () => {
            const md = '![a](gone.png)\\n\\n<img src="raw-gone.png">\\n\\n![k](keep.png)';
            const el = await MerlinMarkdown.render(md, host);
            document.body.appendChild(el);
        })()"""
    )
    page.wait_for_function(
        "[...document.images].every(i => i.complete) && document.images.length === 1"
    )
    assert "/ok.png" in requested
    assert not [p for p in requested if "gone" in p]
    page.close()


DIAGRAM_MD = """```mermaid
flowchart LR
    a["main d'aujourd'hui"] --> b["tes 27 commits, en un seul"]
    b --> c["`**mes retouches** en gras`"] --> d["une cellule vide"]
```
"""


def test_a_diagram_drawn_before_its_font_keeps_its_labels_whole(page_factory):
    # Nothing on the page has used Geist Mono yet: the browser has not fetched
    # it. Measured in the fallback monospace, narrower, the boxes were too
    # small once Geist arrived and the labels were clipped.
    make, _ = page_factory
    page = make("/diagram")
    result = page.evaluate(
        "async (md) => {"
        + HOST_JS
        + """
        const el = await MerlinMarkdown.render(md, host);
        document.body.appendChild(el);
        await document.fonts.ready;
        const labels = [...el.querySelectorAll('.mermaid-diagram svg .node foreignObject')];
        const over = labels.map(fo => {
            const box = parseFloat(fo.getAttribute('width'));
            const scale = fo.getBoundingClientRect().width / box;
            const range = document.createRange();
            range.selectNodeContents(fo.querySelector('p') || fo);
            const text = range.getBoundingClientRect().width / scale;
            return [fo.textContent, Math.round(box), Math.round(text)];
        }).filter(([, box, text]) => text > box + 0.5);
        const mono = [...document.fonts].filter(
            f => f.family.includes('Geist Mono') && f.status === 'loaded');
        return {labels: labels.length, over, mono: mono.length,
                bold: !!el.querySelector('.node strong, .node b')};
    }""",
        DIAGRAM_MD,
    )
    assert result["labels"] == 4
    assert result["bold"]
    assert result["mono"] > 0  # the labels are drawn in Geist Mono
    assert result["over"] == []
    page.close()


LONG_LABEL_MD = """```mermaid
flowchart TB
    a["chaque commande, avec son tick"] --> b["Un tick : les commandes,<br/>puis les règles"]
```
"""


def test_a_long_label_wraps_on_a_scaled_screen(playwright):
    # Mermaid wraps a label only when its measured width equals the wrapping
    # width exactly; at a device scale of 4/3 the measure is a hair off, the
    # label stayed on one line and its box clipped it.
    browser = playwright.chromium.launch(
        headless=True, args=["--force-device-scale-factor=1.333"]
    )
    try:
        page = open_page(browser, serve_from([]), "/diagram")
        result = page.evaluate(
            "async (md) => {"
            + HOST_JS
            + """
            const el = await MerlinMarkdown.render(md, host);
            document.body.appendChild(el);
            await document.fonts.ready;
            return [...el.querySelectorAll('.mermaid-diagram svg .node foreignObject')].map(fo => {
                const box = parseFloat(fo.getAttribute('width'));
                const scale = fo.getBoundingClientRect().width / box;
                const range = document.createRange();
                range.selectNodeContents(fo.querySelector('p') || fo);
                const text = range.getBoundingClientRect().width / scale;
                return [fo.textContent, Math.round(box), Math.round(text)];
            });
        }""",
            LONG_LABEL_MD,
        )
    finally:
        browser.close()
    assert len(result) == 2
    assert [r for r in result if r[2] > r[1] + 0.5] == []
