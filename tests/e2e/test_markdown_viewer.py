"""E2E tests of the image viewer of rendered markdown (MerlinMarkdown.viewer).

One fixture document, rendered by the Files page of a throwaway Merlin
(conftest.py) and by a page `merlin export md` wrote, served by a local
static server. The document holds three images, an image inside a link, a
16 px icon, a broken image, a mermaid fence and a `.mmd` image: five items
open, in document order (first, second, the fence, third, the .mmd).

Files page: a click opens the right item, the counter, the arrows and the
buttons move and stop at the ends, Escape closes and stays on the document
(not the parent), the arrows never change the file, the browser back closes
it and a later forward neither reopens nor navigates, the linked image
follows its link, the icon and the broken image do not open, a diagram opens
as an SVG clone that leaves with the viewer, focus returns to the opener,
the scroll position holds, Enter opens and Tab stays inside, a touch swipe
moves and a backdrop tap closes at a phone viewport.

Export: the viewer opens and moves, Open original points to the exported
image, and no request leaves the site.
"""

import base64
import functools
import http.server
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def _svg(width: int, height: int, label: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">'
        f'<rect width="{width}" height="{height}" fill="#345"/>'
        f'<text x="10" y="30" fill="#eee" font-size="24">{label}</text></svg>'
    )


FILLER = "\n\n".join(
    f"Filler paragraph {i} to make the page scroll." for i in range(40)
)

DOC = (
    textwrap.dedent("""\
    # Viewer

    ![first](img/one.svg)

    ![second](img/two.svg)

    ```mermaid
    graph LR
        A[Alpha] --> B[Beta]
    ```

    [![linked](img/linked.svg)](other.md)

    ![icon](img/icon.svg)

    ![broken](img/missing.png)

    """)
    + FILLER
    + textwrap.dedent("""\


    ![third](img/three.svg)

    ![flow](flow.mmd)

    The end.
    """)
)

# Every item drawn and every image settled (the icon's button role is gone
# once it has loaded and been measured).
READY = (
    "document.querySelectorAll('.markdown-body .mermaid-diagram svg').length === 2"
    " && Array.from(document.querySelectorAll('.markdown-body img')).every(i => i.complete)"
    " && !document.querySelector('.markdown-body img[alt=icon]').hasAttribute('role')"
)

COUNTER = ".md-viewer-counter"
# Two animation frames: a wheel or a style change has landed.
FRAMES = "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
OVERLAY = ".md-viewer"


@pytest.fixture(scope="module")
def docs(tmp_path_factory):
    root = tmp_path_factory.mktemp("viewer-repo")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "img").mkdir()
    (root / "viewer.md").write_text(DOC)
    (root / "other.md").write_text("# Other\n\nThe linked page.\n")
    (root / "img/one.svg").write_text(_svg(400, 300, "one"))
    (root / "img/two.svg").write_text(_svg(300, 400, "two"))
    (root / "img/three.svg").write_text(_svg(600, 200, "three"))
    (root / "img/linked.svg").write_text(_svg(200, 100, "linked"))
    (root / "img/icon.svg").write_text(_svg(16, 16, ""))
    (root / "flow.mmd").write_text("graph TD\n    X[Start] --> Y[End]\n")
    # A diagram export sized only by its viewBox (no width, no height): both
    # engines give it 300x150 natural pixels, it opens. Alone in its
    # document: no counter, no arrows.
    (root / "img/viewbox.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 400">'
        '<rect width="800" height="400" fill="#345"/></svg>'
    )
    (root / "single.md").write_text("# Single\n\n![wide](img/viewbox.svg)\n")
    # A data: image opens, with no Open original (a browser will not open a
    # data: URL in a tab).
    data = base64.b64encode(_svg(200, 100, "data").encode()).decode()
    (root / "data.md").write_text(
        f"# Data\n\n![inline](data:image/svg+xml;base64,{data})\n"
    )
    return root


@pytest.fixture(scope="module", params=["chromium", "firefox"])
def browser(request):
    with sync_playwright() as p:
        b = getattr(p, request.param).launch(headless=True)
        b.engine = request.param
        yield b
        b.close()


def open_files(browser, server, docs, name="viewer.md", ready=READY, **ctx):
    context = browser.new_context(**{"viewport": {"width": 1200, "height": 800}, **ctx})
    page = context.new_page()
    page.goto(f"{server}/files{docs / name}")
    page.wait_for_function(ready, timeout=20000)
    # The rendered document, to tell a re-render from the same view.
    page.evaluate("window.__doc = document.querySelector('.markdown-body')")
    return page


def same_document(page) -> bool:
    return page.evaluate(
        "window.__doc === document.querySelector('.markdown-body') && window.__doc.isConnected"
    )


def closed(page) -> None:
    page.wait_for_function(
        "!document.querySelector('.md-viewer')"
        " && !document.documentElement.classList.contains('md-viewer-lock')"
    )


def counter(page) -> str:
    return page.locator(COUNTER).text_content()


def img(alt: str) -> str:
    return f".markdown-body img[alt={alt}]"


# ---------------------------------------------------------------------------
# Files page
# ---------------------------------------------------------------------------


def test_click_opens_the_item_and_the_arrows_stop_at_the_ends(browser, server, docs):
    page = open_files(browser, server, docs)
    url = page.url
    page.click(img("first"))
    page.wait_for_selector(OVERLAY)
    assert counter(page) == "1 / 5"
    assert page.locator(".md-viewer-caption").text_content() == "first"
    assert page.get_attribute(".md-viewer-stage img", "src").endswith("one.svg")
    assert page.locator(".md-viewer-prev").is_disabled()
    assert page.get_attribute(OVERLAY, "role") == "dialog"
    assert page.get_attribute(OVERLAY, "aria-modal") == "true"
    labelled = page.get_attribute(OVERLAY, "aria-labelledby")
    assert page.locator(f"#{labelled}").text_content() == "first"
    assert page.get_attribute(COUNTER, "aria-live") == "polite"

    page.keyboard.press("ArrowRight")
    assert counter(page) == "2 / 5"
    page.click(".md-viewer-next")
    assert counter(page) == "3 / 5"
    assert page.locator(".md-viewer-stage svg.md-viewer-item").count() == 1
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    assert counter(page) == "5 / 5"
    assert page.locator(".md-viewer-next").is_disabled()
    # At the end the arrow does nothing, and never opens the sibling file.
    page.keyboard.press("ArrowRight")
    assert counter(page) == "5 / 5"
    # A click on the disabled arrow is swallowed: it does not close.
    box = page.locator(".md-viewer-next").bounding_box()
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.evaluate(FRAMES)
    assert page.locator(OVERLAY).count() == 1
    assert counter(page) == "5 / 5"
    page.keyboard.press("ArrowLeft")
    assert counter(page) == "4 / 5"
    assert page.locator(".md-viewer-caption").text_content() == "third"
    assert page.url == url and same_document(page)
    page.context.close()


def test_escape_closes_and_stays_on_the_document(browser, server, docs):
    page = open_files(browser, server, docs)
    url = page.url
    page.click(img("first"))
    page.wait_for_selector(OVERLAY)
    page.keyboard.press("Escape")
    closed(page)
    # The viewer's entry is consumed and the document is not re-rendered.
    page.wait_for_function("history.state === null")
    assert page.url == url and same_document(page)
    assert page.locator("#file-view").is_visible()
    assert page.evaluate("document.activeElement.getAttribute('alt')") == "first"
    # A second Escape is the Files page's again: the parent directory.
    page.keyboard.press("Escape")
    page.wait_for_function(f"location.pathname === {repr('/files' + str(docs))}")
    page.context.close()


def test_the_browser_back_closes_and_a_forward_does_not_reopen(browser, server, docs):
    page = open_files(browser, server, docs)
    url = page.url
    page.click(img("second"))
    page.wait_for_selector(OVERLAY)
    page.go_back()
    closed(page)
    assert page.url == url and same_document(page)
    page.go_forward()
    page.wait_for_function("history.state && history.state.merlinImageViewer")
    assert page.locator(OVERLAY).count() == 0
    assert page.url == url and same_document(page)
    page.go_back()
    page.wait_for_function("history.state === null")
    assert page.locator(OVERLAY).count() == 0
    assert page.url == url and same_document(page)
    # The viewer opens again from there.
    page.click(img("second"))
    page.wait_for_selector(OVERLAY)
    assert counter(page) == "2 / 5"
    page.keyboard.press("Escape")
    closed(page)
    page.context.close()


def test_the_linked_image_follows_its_link(browser, server, docs):
    page = open_files(browser, server, docs)
    page.click(img("linked"))
    page.wait_for_function("location.pathname.endsWith('/other.md')")
    page.wait_for_selector(".markdown-body h1:text('Other')")
    assert page.locator(OVERLAY).count() == 0
    page.context.close()


def test_the_icon_and_the_broken_image_do_not_open(browser, server, docs):
    page = open_files(browser, server, docs)
    for alt in ("icon", "broken"):
        assert page.get_attribute(img(alt), "role") is None
        page.click(img(alt))
    page.click(img("first"))
    page.wait_for_selector(OVERLAY)
    # The first image is the first item: neither of the two is in the sequence.
    assert counter(page) == "1 / 5"
    assert page.get_attribute(img("linked"), "role") is None
    marked = page.eval_on_selector_all(
        ".markdown-body [role=button]",
        "els => els.map(e => e.getAttribute('aria-label'))",
    )
    assert marked == [
        "Open image: first",
        "Open image: second",
        "Open diagram",
        "Open image: third",
        "Open diagram",
    ]
    page.context.close()


def test_a_diagram_opens_as_an_svg_clone_that_leaves_with_the_viewer(
    browser, server, docs
):
    page = open_files(browser, server, docs)
    page.click(".markdown-body .mermaid-diagram >> nth=0")
    page.wait_for_selector(OVERLAY)
    assert counter(page) == "3 / 5"
    assert page.locator(".md-viewer-caption").text_content() == "Diagram"
    assert page.locator(".md-viewer-stage img").count() == 0
    assert page.locator(".md-viewer-original").is_hidden()
    clone = page.locator(".md-viewer-stage svg.md-viewer-item")
    assert "Alpha" in clone.text_content()
    # Fitted to the stage: larger than in the text column, mermaid's inline
    # max-width overridden.
    box = clone.bounding_box()
    source = page.locator(".markdown-body .mermaid-diagram svg >> nth=0").bounding_box()
    assert box["width"] > source["width"]
    assert box["width"] <= 1200 and box["height"] <= 800
    # The id-scoped style of mermaid still reaches the clone's labels.
    font = page.evaluate(
        "getComputedStyle(document.querySelector('.md-viewer-stage svg .nodeLabel')"
        " || document.querySelector('.md-viewer-stage svg text')).fontFamily"
    )
    assert "Geist Mono" in font
    page.keyboard.press("ArrowRight")
    assert page.locator(".md-viewer-stage svg").count() == 0
    page.keyboard.press("Escape")
    closed(page)
    assert page.locator("svg.md-viewer-item").count() == 0
    page.context.close()


def test_the_scroll_holds_and_the_page_behind_does_not_move(browser, server, docs):
    page = open_files(browser, server, docs)
    page.locator(img("third")).scroll_into_view_if_needed()
    before = page.evaluate("window.scrollY")
    assert before > 0
    page.click(img("third"))
    page.wait_for_selector(OVERLAY)
    assert counter(page) == "4 / 5"
    # Locked while open: the page behind does not scroll under the wheel.
    assert (
        page.evaluate("getComputedStyle(document.documentElement).overflow") == "hidden"
    )
    page.mouse.move(600, 400)
    page.mouse.wheel(0, 600)
    page.evaluate(FRAMES)
    assert page.evaluate("window.scrollY") == before
    page.keyboard.press("Escape")
    closed(page)
    page.wait_for_function("history.state === null")
    assert page.evaluate("window.scrollY") == before
    assert page.evaluate("document.activeElement.getAttribute('alt')") == "third"
    page.context.close()


def test_enter_opens_and_tab_stays_inside(browser, server, docs):
    page = open_files(browser, server, docs)
    page.focus(img("second"))
    page.keyboard.press("Enter")
    page.wait_for_selector(OVERLAY)
    assert counter(page) == "2 / 5"
    for _ in range(6):
        page.keyboard.press("Tab")
        assert page.evaluate("!!document.activeElement.closest('.md-viewer')")
    page.keyboard.press("Shift+Tab")
    assert page.evaluate("!!document.activeElement.closest('.md-viewer')")
    page.click(".md-viewer-close")
    closed(page)
    page.wait_for_function("history.state === null")
    assert same_document(page)
    # Space on a focused diagram opens it.
    page.focus(".markdown-body .mermaid-diagram >> nth=1")
    page.keyboard.press(" ")
    page.wait_for_selector(OVERLAY)
    assert counter(page) == "5 / 5"
    page.keyboard.press("Escape")
    closed(page)
    page.context.close()


def test_a_backdrop_click_closes_and_a_click_on_the_item_does_not(
    browser, server, docs
):
    page = open_files(browser, server, docs)
    url = page.url
    page.click(img("first"))
    page.wait_for_selector(OVERLAY)
    page.click(".md-viewer-stage img")
    assert page.locator(OVERLAY).count() == 1
    stage = page.locator(".md-viewer-stage").bounding_box()
    page.mouse.click(stage["x"] + 30, stage["y"] + 30)
    closed(page)
    page.wait_for_function("history.state === null")
    assert page.url == url and same_document(page)
    page.context.close()


def test_modified_arrows_never_reach_the_files_page(browser, server, docs):
    page = open_files(browser, server, docs)
    url = page.url
    page.click(img("second"))
    page.wait_for_selector(OVERLAY)
    for key in ("Shift+ArrowLeft", "Shift+ArrowRight", "Control+ArrowRight"):
        page.keyboard.press(key)
        page.evaluate(FRAMES)
        assert page.locator(OVERLAY).count() == 1, key
        assert counter(page) == "2 / 5", key
        assert page.url == url and same_document(page), key
    page.keyboard.press("Escape")
    closed(page)
    page.context.close()


def test_navigating_away_closes_without_a_trace(browser, server, docs):
    page = open_files(browser, server, docs)
    page.locator(img("third")).scroll_into_view_if_needed()
    # To the directory: the Files page hides its file view, the document
    # stays in the DOM.
    page.click(img("third"))
    page.wait_for_selector(OVERLAY)
    length = page.evaluate("history.length")
    page.evaluate("document.getElementById('file-back-btn').click()")
    closed(page)
    page.wait_for_function(f"location.pathname === {repr('/files' + str(docs))}")
    assert page.locator("#dir-view").is_visible()
    assert page.evaluate("history.length") == length + 1
    page.context.close()

    # To the previous file (viewer.md sorts last): the document is replaced.
    page = open_files(browser, server, docs)
    page.click(img("first"))
    page.wait_for_selector(OVERLAY)
    length = page.evaluate("history.length")
    page.evaluate("document.getElementById('file-prev-btn').click()")
    closed(page)
    page.wait_for_function("!location.pathname.endsWith('/viewer.md')")
    assert not same_document(page)
    assert page.evaluate("history.length") == length + 1
    page.context.close()


def test_a_stale_entry_behind_a_directory_routes_again(browser, server, docs):
    page = open_files(browser, server, docs)
    url = page.url
    page.click(img("first"))
    page.wait_for_selector(OVERLAY)
    page.go_back()
    closed(page)
    page.go_forward()
    page.wait_for_function("history.state && history.state.merlinImageViewer")
    # From the stale entry, Escape is the Files page's: the parent directory.
    page.keyboard.press("Escape")
    page.wait_for_function(f"location.pathname === {repr('/files' + str(docs))}")
    assert page.locator("#dir-view").is_visible()
    # Back onto the stale entry: the document is rendered again, the view and
    # the URL agree.
    page.go_back()
    page.wait_for_function("history.state && history.state.merlinImageViewer")
    page.wait_for_selector("#file-view .markdown-body", state="visible")
    assert page.url == url
    assert page.locator("#dir-view").is_hidden()
    page.go_back()
    page.wait_for_function("history.state === null")
    page.wait_for_selector("#file-view .markdown-body", state="visible")
    assert page.url == url
    assert page.locator("#dir-view").is_hidden()
    page.context.close()


def test_a_single_viewbox_svg_opens_alone(browser, server, docs):
    page = open_files(
        browser,
        server,
        docs,
        name="single.md",
        ready="Array.from(document.querySelectorAll('.markdown-body img')).every(i => i.complete)"
        " && document.querySelectorAll('.markdown-body img').length === 1",
    )
    assert (
        page.evaluate("document.querySelector('.markdown-body img').naturalWidth") > 0
    )
    page.click(img("wide"))
    page.wait_for_selector(OVERLAY)
    assert page.locator(".md-viewer-caption").text_content() == "wide"
    assert page.locator(COUNTER).is_hidden()
    assert page.locator(".md-viewer-prev").is_hidden()
    assert page.locator(".md-viewer-next").is_hidden()
    assert page.locator(".md-viewer-original").is_visible()
    page.keyboard.press("Escape")
    closed(page)
    page.context.close()


def test_a_data_image_opens_without_open_original(browser, server, docs):
    page = open_files(
        browser,
        server,
        docs,
        name="data.md",
        ready="document.querySelector('.markdown-body img')"
        " && document.querySelector('.markdown-body img').complete",
    )
    page.click(img("inline"))
    page.wait_for_selector(OVERLAY)
    assert page.get_attribute(".md-viewer-stage img", "src").startswith(
        "data:image/svg+xml"
    )
    assert page.locator(".md-viewer-original").is_hidden()
    assert page.get_attribute(".md-viewer-original", "href") is None
    page.keyboard.press("Escape")
    closed(page)
    page.context.close()


def _swipe(page, start, end):
    cdp = page.context.new_cdp_session(page)
    cdp.send(
        "Input.dispatchTouchEvent",
        {"type": "touchStart", "touchPoints": [{"x": start[0], "y": start[1]}]},
    )
    cdp.send(
        "Input.dispatchTouchEvent",
        {"type": "touchMove", "touchPoints": [{"x": end[0], "y": end[1]}]},
    )
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    cdp.detach()


def test_a_swipe_moves_and_a_backdrop_tap_closes_on_a_phone(browser, server, docs):
    if browser.engine != "chromium":
        pytest.skip("real touch events are dispatched through the Chromium protocol")
    page = open_files(
        browser,
        server,
        docs,
        viewport={"width": 390, "height": 844},
        has_touch=True,
        is_mobile=True,
    )
    url = page.url
    box = page.locator(img("first")).bounding_box()
    page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.wait_for_selector(OVERLAY)
    assert counter(page) == "1 / 5"
    _swipe(page, (300, 420), (120, 430))
    page.wait_for_function(
        "document.querySelector('.md-viewer-counter').textContent === '2 / 5'"
    )
    _swipe(page, (100, 420), (300, 415))
    page.wait_for_function(
        "document.querySelector('.md-viewer-counter').textContent === '1 / 5'"
    )
    # Too much vertical drift is not a swipe.
    _swipe(page, (300, 300), (120, 500))
    assert counter(page) == "1 / 5"
    # A tap on the disabled previous arrow is swallowed.
    prev = page.locator(".md-viewer-prev").bounding_box()
    page.touchscreen.tap(prev["x"] + prev["width"] / 2, prev["y"] + prev["height"] / 2)
    page.evaluate(FRAMES)
    assert page.locator(OVERLAY).count() == 1
    assert counter(page) == "1 / 5"
    # A tap on the item does nothing, one below it closes.
    item = page.locator(".md-viewer-stage img").bounding_box()
    page.touchscreen.tap(item["x"] + item["width"] / 2, item["y"] + item["height"] / 2)
    assert page.locator(OVERLAY).count() == 1
    stage = page.locator(".md-viewer-stage").bounding_box()
    assert item["y"] + item["height"] < stage["y"] + stage["height"] - 40
    page.touchscreen.tap(195, stage["y"] + stage["height"] - 20)
    closed(page)
    page.wait_for_function("history.state === null")
    assert page.url == url and same_document(page)
    page.context.close()


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def static_url(docs, tmp_path_factory):
    out = tmp_path_factory.mktemp("viewer-site") / "site"
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "cli.py"),
            "export",
            "md",
            "viewer.md",
            "--follow",
            "--out",
            str(out),
        ],
        cwd=docs,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    handler = functools.partial(_QuietHandler, directory=str(out))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_the_viewer_in_an_export(browser, static_url):
    context = browser.new_context(viewport={"width": 1200, "height": 800})
    page = context.new_page()
    requests: list[str] = []
    page.on("request", lambda r: requests.append(r.url))
    page.goto(f"{static_url}/viewer.html")
    page.wait_for_selector("html[data-rendered]", state="attached", timeout=20000)
    # The broken image was never exported: it is cut to its alt text.
    page.wait_for_function(READY)
    assert page.locator(".markdown-body .export-cut").text_content() == "broken"

    page.click(img("first"))
    page.wait_for_selector(OVERLAY)
    assert counter(page) == "1 / 5"
    original = page.get_attribute(".md-viewer-original", "href")
    assert original.startswith(static_url + "/") and original.endswith("one.svg")
    assert page.get_attribute(".md-viewer-original", "target") == "_blank"
    assert page.get_attribute(".md-viewer-original", "rel") == "noopener"
    assert page.evaluate(f"fetch({original!r}).then(r => r.status)") == 200
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    assert counter(page) == "3 / 5"
    assert page.locator(".md-viewer-stage svg.md-viewer-item").count() == 1
    page.keyboard.press("ArrowRight")
    assert page.get_attribute(".md-viewer-stage img", "src").endswith("three.svg")
    page.keyboard.press("Escape")
    closed(page)
    page.wait_for_function("history.state === null")
    outside = [r for r in requests if not r.startswith(static_url + "/")]
    assert outside == []
    context.close()
