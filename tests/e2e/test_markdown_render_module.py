"""The shared markdown renderer (files/static/markdown-render.js) in a real
browser, on its own: no Merlin server, a page served by route interception
from a fake origin with marked and the module, and a host written here.

Covers what node cannot (the DOM): a very long document arrives whole (an
unbounded argument spread once overflowed Chromium's stack), a cut link with
many children keeps them all, a host's null cuts links and images, an
image the host cut or has not resolved yet is never requested, and a
diagram drawn before its font was ever used keeps every label inside its
box (mermaid measures the labels as it draws), latin-ext and bold labels
included, every Geist Mono face loaded once per page, a face that fails
neither blocking the render nor ending the wait for the others, and a label
too long for one line wraps on a screen scaled by 133 % or 175 % (the
vendored mermaid is patched).
"""

import time

from pathlib import Path

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import TimeoutError as PlaywrightTimeout  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "http://render.test"

# UTF-8 as on the Files page and an exported page: mermaid decodes its entity
# codes with literal non-ASCII characters in its source.
PAGE = """<!doctype html><html><head><meta charset="utf-8">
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


MONO_LATIN = "/fonts/GeistMono-latin.woff2"
MONO_LATIN_EXT = "/fonts/GeistMono-latin-ext.woff2"


def serve_from(requested: list[str], missing: frozenset[str] = frozenset()):
    def serve(route):
        path = route.request.url[len(ORIGIN) :].split("?")[0]
        requested.append(path)
        if path in ASSETS and path not in missing:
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

    def make(path="/", missing: frozenset[str] = frozenset()):
        requested.clear()
        return open_page(browser, serve_from(requested, missing), path)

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
    d --> e["Za#380;#243;#322;#263; g#281;#347;l#261; ja#378;#324;"]
    e --> f["<b>Za#380;#243;#322;#263; g#281;#347;l#261;</b>"]
```
"""

# The latin-ext labels as the page shows them: mermaid decodes the entity
# codes itself, so the diagram's source never names these characters.
LATIN_EXT = "Zażółć gęślą jaźń"
LATIN_EXT_BOLD = "Zażółć gęślą"

# measure(el): each node label of the diagrams in `el`, its box (the
# foreignObject, in SVG units) and its text (in the same units, unrounded),
# with the number of line boxes the text spans.
MEASURE_JS = """
function measure(el) {
    return [...el.querySelectorAll('.mermaid-diagram svg .node foreignObject')].map(fo => {
        const boxW = parseFloat(fo.getAttribute('width'));
        const boxH = parseFloat(fo.getAttribute('height'));
        const scale = fo.getBoundingClientRect().width / boxW;
        const range = document.createRange();
        range.selectNodeContents(fo.querySelector('p') || fo);
        const text = range.getBoundingClientRect();
        const tops = [...range.getClientRects()]
            .filter(r => r.width > 0 && r.height > 0)
            .map(r => r.top / scale)
            .sort((a, b) => a - b);
        let lines = 0;
        let last = -Infinity;
        for (const top of tops) {
            if (top - last > 8) { lines += 1; last = top; }
        }
        return {label: fo.textContent, bold: !!fo.querySelector('b, strong'),
                boxW, boxH, textW: text.width / scale, textH: text.height / scale, lines};
    });
}
function geistMono() {
    return [...document.fonts].filter(
        f => f.family.replace(/["']/g, '') === 'Geist Mono').map(f => f.status);
}
"""

# Half a pixel of tolerance for the engine's own rounding, nothing rounded.
TOLERANCE = 0.5


def overflowing(labels):
    return [
        lab
        for lab in labels
        if lab["textW"] > lab["boxW"] + TOLERANCE
        or lab["textH"] > lab["boxH"] + TOLERANCE
    ]


def test_diagrams_drawn_before_their_font_keep_their_labels_whole(page_factory):
    # Nothing on the page has used Geist Mono yet: the browser has not fetched
    # it. Measured in the fallback monospace, narrower, the boxes were too
    # small once Geist arrived and the labels were clipped. The latin-ext
    # labels come from entity codes and one is bold: only loading every face
    # the page declares covers them.
    make, _ = page_factory
    page = make("/diagram")
    result = page.evaluate(
        "async (md) => {"
        + HOST_JS
        + MEASURE_JS
        + """
        const loads = [];
        const load = FontFace.prototype.load;
        FontFace.prototype.load = function () { loads.push(this.family); return load.call(this); };
        const bounds = [];
        const cleared = [];
        const setTimeout_ = window.setTimeout;
        const clearTimeout_ = window.clearTimeout;
        window.setTimeout = (fn, ms, ...rest) => {
            const id = setTimeout_(fn, ms, ...rest);
            if (ms === 5000) bounds.push(id);
            return id;
        };
        window.clearTimeout = (id) => { cleared.push(id); clearTimeout_(id); };
        // Two diagrams in one document, then a second document: one wait.
        const el = await MerlinMarkdown.render(md + '\\n' + md, host);
        document.body.appendChild(el);
        const again = await MerlinMarkdown.render(md, host);
        document.body.appendChild(again);
        await document.fonts.ready;
        return {labels: measure(el).concat(measure(again)), mono: geistMono(),
                loads: loads.length, bounds: bounds.length,
                uncleared: bounds.filter(id => !cleared.includes(id)).length};
    }""",
        DIAGRAM_MD,
    )
    labels = result["labels"]
    assert len(labels) == 18
    texts = [lab["label"] for lab in labels]
    assert texts.count(LATIN_EXT) == 3
    assert [
        lab["label"] for lab in labels if lab["bold"] and LATIN_EXT_BOLD in lab["label"]
    ]
    assert [lab for lab in labels if lab["bold"] and "retouches" in lab["label"]]
    assert result["mono"] == ["loaded"] * 6  # every declared face, all loaded
    assert result["loads"] == 6  # once per page, not once per diagram
    assert result["bounds"] == 1 and result["uncleared"] == 0
    assert overflowing(labels) == []
    page.close()


def test_a_font_that_fails_lets_the_diagram_render_promptly(page_factory):
    make, _ = page_factory
    page = make("/diagram", missing=frozenset({MONO_LATIN, MONO_LATIN_EXT}))
    result = page.evaluate(
        "async (md) => {"
        + HOST_JS
        + MEASURE_JS
        + """
        const start = performance.now();
        const el = await MerlinMarkdown.render(md, host);
        const elapsed = performance.now() - start;
        document.body.appendChild(el);
        return {elapsed, labels: measure(el), mono: geistMono(),
                errors: el.querySelectorAll('.mermaid-error').length};
    }""",
        DIAGRAM_MD,
    )
    assert result["mono"] == ["error"] * 6  # every face really failed
    assert result["elapsed"] < 2500  # well under the 5 s bound
    assert result["errors"] == 0
    assert len(result["labels"]) == 6
    assert overflowing(result["labels"]) == []
    page.close()


def test_a_failed_face_does_not_end_the_wait_for_the_others(page_factory):
    # The latin-ext file answers 404 while the latin one is held: the diagram
    # waits for the latin faces, it does not draw in the fallback font as
    # soon as the first face fails.
    make, _ = page_factory
    held = []
    page = make("/diagram", missing=frozenset({MONO_LATIN_EXT}))

    def hold(route):
        held.append(route)

    page.route(f"{ORIGIN}{MONO_LATIN}", hold)
    page.evaluate(
        "(md) => {"
        + HOST_JS
        + MEASURE_JS
        + """
        window.measure = measure;
        MerlinMarkdown.render(md, host).then(el => {
            document.body.appendChild(el);
            window.rendered = el;
        });
    }""",
        DIAGRAM_MD,
    )
    # Mermaid is loaded, the latin-ext faces failed, the latin ones load.
    page.wait_for_function(
        """typeof mermaid !== 'undefined' && (() => {
            const mono = [...document.fonts].filter(
                f => f.family.replace(/["']/g, '') === 'Geist Mono');
            return mono.filter(f => f.status === 'error').length === 3
                && mono.filter(f => f.status === 'loading').length === 3;
        })()"""
    )
    assert held
    start = time.monotonic()
    with pytest.raises(PlaywrightTimeout):
        page.wait_for_function("window.rendered", timeout=500)
    assert time.monotonic() - start < 4  # still inside the 5 s bound
    for route in held:
        ctype, body = ASSETS[MONO_LATIN]
        route.fulfill(status=200, content_type=ctype, body=body)
    page.wait_for_function("window.rendered")
    result = page.evaluate(
        """async () => {
        await document.fonts.ready;
        return {labels: window.measure(window.rendered),
                errors: window.rendered.querySelectorAll('.mermaid-error').length};
    }"""
    )
    assert result["errors"] == 0
    assert len(result["labels"]) == 6
    assert overflowing(result["labels"]) == []
    page.close()


LONG_LABEL = "chaque commande, avec son tick"
LONG_LABEL_MD = f"""```mermaid
flowchart TB
    a["{LONG_LABEL}"] --> b["Un tick : les commandes,<br/>puis les règles"]
```
"""


@pytest.mark.parametrize("scale", ["1.333", "1.75"])
def test_a_long_label_wraps_on_a_scaled_screen(playwright, scale):
    # Mermaid wraps a label only when its measured width equals the wrapping
    # width exactly; at a device scale of 4/3 or 7/4 the measure is a hair
    # off, the label stayed on one line and its box clipped it. CDP device
    # emulation does not reproduce it, the launch flag does.
    browser = playwright.chromium.launch(
        headless=True, args=[f"--force-device-scale-factor={scale}"]
    )
    try:
        page = open_page(browser, serve_from([]), "/diagram")
        result = page.evaluate(
            "async (md) => {"
            + HOST_JS
            + MEASURE_JS
            + """
            const el = await MerlinMarkdown.render(md, host);
            document.body.appendChild(el);
            await document.fonts.ready;
            return measure(el);
        }""",
            LONG_LABEL_MD,
        )
    finally:
        browser.close()
    labels = result
    assert len(labels) == 2
    (long,) = [lab for lab in labels if lab["label"] == LONG_LABEL]
    assert long["lines"] >= 2  # it wrapped
    assert overflowing(labels) == []
