"""E2E tests of `merlin export md`: the exported site in a real browser.

The site is written by the real command into a temp directory and served by
a local static server (`http.server`, a free port), like the share server's
`file_server`. Covered:

- parity: the fixture document rendered by the Files page (a throwaway
  Merlin, conftest.py) and by the export gives the same `.markdown-body`
  once the URL attributes and the mermaid ids are set aside;
- the guard: a page whose markdown is tampered after the export (links and
  images to files that sit in the served directory but were not exported,
  reference links, raw HTML of every loading kind) renders with no
  reference outside the manifest, never requests those files, and keeps the
  link texts;
- no request leaves the site;
- links between pages with a fragment, the in-page anchor scroll,
  `index.html`, mermaid, the theme tokens.
"""

import functools
import http.server
import json
import re
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from export.site import inline_json  # noqa: E402

FLOW_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50">'
    '<rect width="100" height="50" fill="#222"/></svg>'
)

ENTRY = textwrap.dedent("""\
    # Export Parity

    Paragraph with **bold**, *italic*, ~~struck~~ and `inline code`.

    See [the other page](other.md#far-section), [external](https://example.com)
    and [the anchor](#anchor-target).

    ## Code

    ```python
    def hello():
        return "world"
    ```

    ## Table

    | Col A | Col B |
    |-------|-------|
    | one   | two   |

    ## Tasks

    - [x] done
    - [ ] todo

    > A quoted note.

    ![diagram](img/flow.svg)

    ```mermaid
    graph LR
        A --> B
    ```

    ![flow](diagram.mmd)

    ```mermaid
    C4Context
        Person(user, "User", "Someone")
        System(sys, "System", "Does things")
        Rel(user, sys, "Uses")
    ```

    PADDING

    ### Anchor Target

    The end.
    """).replace("PADDING", "\n\n".join(f"Filler paragraph {i}." for i in range(60)))

OTHER = (
    "# Other\n\n[Back](entry.md)\n\n"
    + "\n\n".join(f"Line {i}." for i in range(80))
    + "\n\n## Far Section\n\n"
    + "\n\n".join(f"After {i}." for i in range(80))
    + "\n"
)

# Written into the served directory after the export: never exported, so
# never referenced or requested by a page.
SECRETS = ("secret.md", "secret.png", "secret.css", "secret.mp4")

TAMPERED = textwrap.dedent("""\
    # Tampered

    [ref link][r] and [inline](secret.md) and [kept](other.md) ![alt img](secret.png)

    [r]: secret.md

    <a href="secret.md">raw a</a> <img src="secret.png" alt="raw img"> <img src="img/flow.svg" alt="ok img">

    <a href="../outside.md">climb</a> <a href="%2E%2E/docs/secret.md">encoded climb</a> <a href="/docs/secret.md">absolute</a>

    <iframe src="secret.md"></iframe>
    <iframe srcdoc="<img src='secret.png'>"></iframe>
    <video controls poster="secret.png"><source src="secret.mp4"></video>
    <picture><source srcset="secret.png 1x, img/flow.svg 2x"><img src="img/flow.svg" alt="pic"></picture>
    <div style="background:url(secret.png)">styled</div>
    <div style="background:u\\72 l(secret.png)">escaped</div>
    <object data="secret.md"></object>
    <embed src="secret.png">
    <form action="secret.md"><button formaction="secret.md">go</button></form>
    <table background="secret.png"><tr><td>cell</td></tr></table>
    <svg width="10" height="10"><image href="secret.png" width="5" height="5"/><a xlink:href="secret.md"><text>svg link</text></a><rect fill="url(secret.png#g)" width="2" height="2"/></svg>
    <link rel="stylesheet" href="secret.css">
    <base href="http://evil.example/">
    <meta http-equiv="refresh" content="0; url=secret.md">
    <style>body { background: url(secret.png); }</style>
    <a href="secret.md" ping="secret.md">pinged</a> <a href="other.md" ping="https://e.example/p secret.md">ping list</a>

    <svg width="20" height="20"><a><set attributeName="href" to="secret.md"/><text y="10">smil link</text></a><image width="9" height="9"><set attributeName="href" to="secret.png"/></image><rect mask="image-set(&quot;secret.png&quot; 1x)" width="2" height="2"/></svg>

    <a href="&nbsp;#x">nbsp anchor</a> <img src="&#xFEFF;https://evil.example/x.png" alt="bom img">

    ```mermaid
    flowchart LR
        A[Start] --> B[Spec]
        B --> C["<img src='secret.png' width='10'> label img"]
        D@{ img: "secret.png", label: "image node", pos: "t", w: 30, h: 30, constraint: "off" }
        E@{ img: "img/flow.svg", label: "kept node", pos: "t", w: 30, h: 30, constraint: "off" }
        click B "secret.md"
        click A "other.md"
    ```

    ![clicked](diagram.mmd)
    """)

# The .mmd image of the tampered page, with a click to a file not exported.
TAMPERED_MMD = 'graph TD\n    X[Start] --> Y[End]\n    click Y "secret.md"\n'


# The entry page has three diagrams: a fence, a .mmd image and a C4 diagram.
ENTRY_DIAGRAMS_DRAWN = (
    "document.querySelectorAll('.markdown-body .mermaid-diagram svg').length === 3"
)

# The attributes that can load or link, read back after the render.
URL_ATTRS = (
    "href",
    "src",
    "srcset",
    "poster",
    "data",
    "action",
    "formaction",
    "xlink:href",
    "background",
    "ping",
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    root = tmp_path_factory.mktemp("export-repo")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    docs = root / "docs"
    (docs / "img").mkdir(parents=True)
    (docs / "entry.md").write_text(ENTRY)
    (docs / "other.md").write_text(OTHER)
    (docs / "img/flow.svg").write_text(FLOW_SVG)
    (docs / "diagram.mmd").write_text("graph TD\n    X[Start] --> Y[End]\n")
    return root


def run_export(cwd: Path, *argv: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "cli.py"), "export", "md", *argv],
        cwd=cwd,
        capture_output=True,
        text=True,
    )


@pytest.fixture(scope="module")
def site(repo, tmp_path_factory):
    out = tmp_path_factory.mktemp("export-site") / "site"
    result = run_export(repo, "docs/entry.md", "--follow", "--out", str(out))
    assert result.returncode == 0, result.stderr
    for name in SECRETS:
        (out / name).write_text("secret")
    # The tampered page: the entry's page with markdown the walk never saw.
    html = (out / "entry.html").read_text()
    block = re.compile(
        r'(<script type="application/json" id="merlin-export-page">)(.*?)(</script>)',
        re.S,
    )
    data = json.loads(block.search(html).group(2))
    data["markdown"] = TAMPERED
    data["mmd"] = {"diagram.mmd": TAMPERED_MMD}
    tampered = block.sub(
        lambda m: m.group(1) + inline_json(data) + m.group(3), html, count=1
    )
    (out / "tampered.html").write_text(tampered)
    return out


@pytest.fixture(scope="module")
def static_url(site):
    handler = functools.partial(_QuietHandler, directory=str(site))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="module", params=["chromium", "firefox"])
def browser(request):
    with sync_playwright() as p:
        b = getattr(p, request.param).launch(headless=True)
        yield b
        b.close()


def open_page(browser, url: str, requests: list[str] | None = None, **ctx):
    context = browser.new_context(**{"viewport": {"width": 1200, "height": 800}, **ctx})
    page = context.new_page()
    if requests is not None:
        page.on("request", lambda r: requests.append(r.url))
    page.goto(url)
    page.wait_for_selector("html[data-rendered]", state="attached", timeout=20000)
    return page


def settle(page) -> None:
    """Every request the page makes is out: the fonts loaded and every image
    of the document complete (a condition, not a network-idle guess)."""
    page.wait_for_function(
        "document.fonts.status === 'loaded'"
        " && Array.from(document.images).every(i => i.complete)"
    )


# A .markdown-body with the URL attributes removed, mermaid ids numbered
# away, and each diagram reduced to its text (its geometry follows font
# loading, which is not what parity is about).
NORMALISED_BODY = """() => {
    const body = document.querySelector('.markdown-body').cloneNode(true);
    body.querySelectorAll('.mermaid-diagram svg').forEach(svg => {
        const marker = document.createElement('svg-text');
        marker.textContent = svg.textContent.replace(/\\s+/g, ' ').trim();
        svg.replaceWith(marker);
    });
    body.querySelectorAll('*').forEach(el => {
        for (const a of ['href', 'src', 'data-internal', 'target', 'rel']) el.removeAttribute(a);
    });
    return body.innerHTML.replace(/mermaid-\\d+/g, 'mermaid-N');
}"""


# Each diagram's structure: its element count, the hrefs of its images and its
# stylesheet, mermaid ids numbered away.
DIAGRAM_SHAPES = """() => Array.from(
    document.querySelectorAll('.markdown-body .mermaid-diagram svg')
).map(svg => ({
    elements: svg.querySelectorAll('*').length,
    images: Array.from(svg.querySelectorAll('image')).map(
        i => i.getAttribute('href') || i.getAttribute('xlink:href') || ''),
    style: Array.from(svg.querySelectorAll('style'))
        .map(s => s.textContent).join('').replace(/mermaid-\\d+/g, 'mermaid-N'),
}))"""


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_parity_with_the_files_page(browser, server, repo, static_url):
    exported = open_page(browser, f"{static_url}/entry.html")
    exported.wait_for_function(ENTRY_DIAGRAMS_DRAWN)

    files = browser.new_context(viewport={"width": 1200, "height": 800}).new_page()
    files.goto(f"{server}/files{repo / 'docs/entry.md'}")
    files.wait_for_function(ENTRY_DIAGRAMS_DRAWN)

    ours = exported.evaluate(NORMALISED_BODY)
    theirs = files.evaluate(NORMALISED_BODY)
    assert "hljs" in ours and "<table>" in ours and 'type="checkbox"' in ours
    # The image and the diagrams carry the viewer's button attributes, set at
    # render time by the shared module: the same in both hosts.
    assert "<blockquote>" in ours
    assert (
        '<img alt="diagram" class="md-viewable" tabindex="0" role="button"'
        ' aria-label="Open image: diagram">'
    ) in ours
    assert ours.count('class="mermaid-diagram md-viewable"') == 3
    assert ours == theirs
    # The diagrams went through the export's guard whole: the same structure,
    # the same images (the C4 person icon is a data: image) and the same
    # stylesheet as on the Files page.
    shapes = exported.evaluate(DIAGRAM_SHAPES)
    assert shapes == files.evaluate(DIAGRAM_SHAPES)
    assert all(shape["style"] for shape in shapes)
    assert any(
        href.startswith("data:image/") for shape in shapes for href in shape["images"]
    )
    exported.context.close()
    files.context.close()


def test_the_guard_cuts_every_reference_outside_the_manifest(browser, static_url, site):
    requests: list[str] = []
    page = open_page(browser, f"{static_url}/tampered.html", requests)
    settle(page)
    manifest_outputs = set(
        json.loads(
            (site / "merlin-assets/manifest.js")
            .read_text()
            .split("window.MERLIN_EXPORT_MANIFEST = ", 1)[1]
            .rsplit(";", 1)[0]
        )["files"].values()
    )
    found = page.evaluate(
        """(names) => {
        const body = document.querySelector('.markdown-body');
        const out = [];
        body.querySelectorAll('*').forEach(el => {
            for (const attr of el.attributes) {
                if (names.includes(attr.name) || attr.name === 'srcdoc'
                    || (attr.name === 'style' && /url/i.test(attr.value))
                    || /url\\s*\\(\\s*['"]?\\s*[^#'"\\s]|image-set\\s*\\(|image\\s*\\(|src\\s*\\(|cross-fade\\s*\\(|element\\s*\\(/i.test(attr.value)) {
                    out.push([el.tagName.toLowerCase(), attr.name, attr.value]);
                }
            }
        });
        return {
            refs: out,
            removed: body.querySelectorAll('base, link, meta, script').length,
            styles: Array.from(body.querySelectorAll('style'))
                .filter(s => !s.closest('.mermaid-diagram')).length,
            diagramCss: Array.from(body.querySelectorAll('.mermaid-diagram style'))
                .map(s => s.textContent).join('\\n'),
            diagrams: body.querySelectorAll('.mermaid-diagram svg').length,
            diagramStyles: Array.from(body.querySelectorAll('.mermaid-diagram svg'))
                .map(svg => Array.from(svg.querySelectorAll('style'))
                    .map(st => st.textContent).join('').length),
            urlAnimations: Array.from(body.querySelectorAll('*')).filter(el =>
                /^(set|animate|animatemotion|animatetransform|animatecolor)$/i.test(el.localName)
                && /^\\s*(xlink:)?(href|src)\\s*$/i.test(el.getAttribute('attributeName') || '')).length,
            text: body.textContent,
            cut: Array.from(body.querySelectorAll('span.export-cut')).map(s => s.textContent),
        };
    }""",
        list(URL_ATTRS),
    )
    base = f"{static_url}/"
    for tag, name, value in found["refs"]:
        assert name in URL_ATTRS, (tag, name, value)
        for candidate in (
            [c.strip().split()[0] for c in value.split(",")]
            if name == "srcset"
            else [value]
        ):
            absolute = page.evaluate("(v) => new URL(v, location.href).href", candidate)
            assert absolute.startswith(base), (tag, name, value)
            path = absolute[len(base) :].split("#")[0]
            assert path in manifest_outputs, (tag, name, value)
    # What stayed linked is what the manifest has.
    kept = {(t, n, v) for t, n, v in found["refs"]}
    assert ("a", "href", "other.html") in kept
    assert ("img", "src", "img/flow.svg") in kept
    assert ("source", "srcset", "img/flow.svg 2x") in kept
    # Mermaid's output went through the guard: a click to an exported page is
    # rewritten, the image node of an exported image kept.
    assert any(v == "other.html" for t, n, v in kept if t == "a" and "href" in n)
    assert any(v == "img/flow.svg" for t, n, v in kept if t == "image")
    assert found["removed"] == 0 and found["styles"] == 0
    # Mermaid's own styles stay, pointing only into the page.
    assert found["diagrams"] == 2
    assert all(length > 0 for length in found["diagramStyles"])
    # The SMIL <set attributeName="href"> elements are gone.
    assert found["urlAnimations"] == 0
    assert re.findall(r"url\(\s*['\"]?\s*([^#'\")\s])", found["diagramCss"]) == []
    for text in (
        "ref link",
        "inline",
        "raw a",
        "climb",
        "encoded climb",
        "absolute",
        "svg link",
        "pinged",
        "styled",
        "escaped",
        "smil link",
        "ping list",
        "nbsp anchor",
        "label img",
        "image node",
        "kept node",
    ):
        assert text in found["text"], text
    for alt in ("alt img", "raw img", "bom img"):
        assert alt in found["cut"], alt
    leaked = [r for r in requests if "secret" in r or "outside" in r or "evil" in r]
    assert leaked == []


def test_no_request_leaves_the_site(browser, static_url):
    requests: list[str] = []
    page = open_page(browser, f"{static_url}/index.html", requests)
    page.wait_for_function(ENTRY_DIAGRAMS_DRAWN)
    settle(page)
    assert requests
    outside = [r for r in requests if not r.startswith(static_url + "/")]
    assert outside == []
    assert any(r.endswith("/merlin-assets/mermaid.min.js") for r in requests)
    assert any(r.endswith(".woff2") for r in requests)
    page.context.close()


def test_index_opens_the_entry(browser, static_url):
    page = open_page(browser, f"{static_url}/")
    assert page.url == f"{static_url}/entry.html"
    assert page.title() == "Export Parity"
    assert page.locator(".markdown-body h1").text_content() == "Export Parity"
    page.context.close()


def test_a_link_to_another_page_lands_on_its_section(browser, static_url):
    page = open_page(browser, f"{static_url}/entry.html")
    page.click("a:text('the other page')")
    page.wait_for_url(f"{static_url}/other.html#far-section")
    page.wait_for_selector("html[data-rendered]", state="attached")
    page.wait_for_function(
        "Math.abs(document.getElementById('far-section').getBoundingClientRect().top) < 50"
    )
    assert page.evaluate("window.scrollY") > 0
    page.click("a:text('Back')")
    page.wait_for_url(f"{static_url}/entry.html")
    page.context.close()


def test_the_in_page_anchor_scrolls(browser, static_url):
    page = open_page(browser, f"{static_url}/entry.html")
    assert page.evaluate("window.scrollY") == 0
    page.click("a:text('the anchor')")
    # The target is near the end of the page: it cannot reach the top, it
    # comes into view.
    page.wait_for_function(
        """() => {
        const r = document.getElementById('anchor-target').getBoundingClientRect();
        return window.scrollY > 0 && r.top >= 0 && r.bottom <= window.innerHeight;
    }"""
    )
    page.context.close()


def test_mermaid_renders_the_fence_and_the_mmd_image(browser, static_url):
    page = open_page(browser, f"{static_url}/entry.html")
    page.wait_for_function(ENTRY_DIAGRAMS_DRAWN)
    texts = page.eval_on_selector_all(
        ".markdown-body .mermaid-diagram svg", "els => els.map(e => e.textContent)"
    )
    assert any("Start" in t and "End" in t for t in texts)
    assert page.locator(".mermaid-error").count() == 0
    page.context.close()


def test_the_theme_tokens_apply(browser, static_url):
    page = open_page(browser, f"{static_url}/entry.html")
    token = page.evaluate(
        "getComputedStyle(document.documentElement).getPropertyValue('--bg-primary').trim()"
    )
    assert token.startswith("#")
    rgb = tuple(int(token[i : i + 2], 16) for i in (1, 3, 5))
    background = page.evaluate("getComputedStyle(document.body).backgroundColor")
    assert background == "rgb({}, {}, {})".format(*rgb)
    family = page.evaluate(
        "getComputedStyle(document.querySelector('.markdown-body')).fontFamily"
    )
    assert "Geist" in family
    page.context.close()


def test_the_frame_goes_edge_to_edge_on_a_phone(browser, static_url):
    page = open_page(
        browser,
        f"{static_url}/entry.html",
        viewport={"width": 390, "height": 844},
    )
    frame = page.evaluate(
        """() => {
        const s = getComputedStyle(document.getElementById('export-content'));
        return [s.borderLeftStyle, s.borderTopStyle, s.borderTopLeftRadius,
                document.getElementById('export-content').getBoundingClientRect().width];
    }"""
    )
    assert frame[:3] == ["none", "solid", "0px"]
    assert frame[3] == 390
    page.context.close()


def test_a_page_opened_from_file_renders(browser, site):
    page = open_page(browser, (site / "entry.html").as_uri())
    page.wait_for_function(ENTRY_DIAGRAMS_DRAWN)
    assert page.locator(".markdown-body h1").text_content() == "Export Parity"
    href = page.get_attribute("a:text('the other page')", "href")
    assert href == "other.html#far-section"
    page.context.close()
