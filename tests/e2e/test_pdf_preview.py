"""E2E tests for inline PDF preview (pdf.js).

Run with: uv run scripts.py test-e2e
(installs the needed browsers automatically — see cmd_test_e2e in scripts.py)

pdf.js renders to a 2D canvas (no WebGL), so — unlike the 3D suite — no
swiftshader flags are needed; headless Chromium renders it directly.
"""

import os
import shutil
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import sync_playwright


FIXTURES = Path(__file__).parent.parent / "fixtures"


@pytest.fixture(scope="module")
def test_files(tmp_path_factory):
    """A valid 2-page PDF, a corrupt PDF, and a neighbour file (for sibling
    navigation), copied into a temp dir the file browser can serve."""
    root = tmp_path_factory.mktemp("pdftest")
    shutil.copy(FIXTURES / "sample_2page.pdf", root / "sample_2page.pdf")
    shutil.copy(FIXTURES / "broken.pdf", root / "broken.pdf")
    # Sorts after sample_2page.pdf so #file-next-btn navigates to it.
    (root / "zzz.txt").write_text("neighbour\n")
    return root


@pytest.fixture(scope="module")
def browser_context(server):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1200, "height": 800})
        yield ctx, server
        ctx.close()
        browser.close()


def _open_pdf(ctx, url, file_path, viewport=None, init_script=None):
    """Open a PDF with ?test=1 and wait until it mounts and a page renders."""
    page = ctx.new_page()
    if init_script:
        page.add_init_script(init_script)
    if viewport:
        page.set_viewport_size(viewport)
    page.goto(f"{url}/files{file_path}?test=1", wait_until="networkidle")
    page.wait_for_selector(".pdf-preview", timeout=15000)
    page.wait_for_function(
        "() => window.__merlinPdfTest && window.__merlinPdfTest.numPages > 0",
        timeout=15000,
    )
    page.wait_for_function(
        "() => window.__merlinPdfTest && window.__merlinPdfTest.renderedPageCount > 0",
        timeout=15000,
    )
    return page


# ---------------------------------------------------------------------------
# Mount + page count
# ---------------------------------------------------------------------------


class TestPdfMount:
    def test_pdf_mounts_and_reports_page_count(self, browser_context, test_files):
        ctx, url = browser_context
        page = _open_pdf(ctx, url, str(test_files / "sample_2page.pdf"))
        assert page.query_selector(".pdf-preview") is not None
        assert page.evaluate("() => window.__merlinPdfTest.numPages") == 2
        # One placeholder per page exists
        assert page.eval_on_selector_all(".pdf-page", "els => els.length") == 2
        page.close()

    def test_mobile_viewport_layout(self, browser_context, test_files):
        """Counter pill visible inside the preview wrapper, no header overlap."""
        ctx, url = browser_context
        page = _open_pdf(
            ctx,
            url,
            str(test_files / "sample_2page.pdf"),
            viewport={"width": 375, "height": 667},
        )
        box = page.evaluate("""() => {
            const pill = document.querySelector('.pdf-counter');
            const wrap = document.querySelector('.pdf-preview');
            if (!pill || !wrap) return null;
            const p = pill.getBoundingClientRect();
            const w = wrap.getBoundingClientRect();
            return {
                visible: p.width > 0 && p.height > 0,
                inside: p.top >= w.top - 1 && p.right <= w.right + 1,
            };
        }""")
        assert box is not None
        assert box["visible"] is True
        assert box["inside"] is True

        header_bottom = page.evaluate(
            "() => document.querySelector('#file-header').getBoundingClientRect().bottom"
        )
        preview_top = page.evaluate(
            "() => document.querySelector('.pdf-preview').getBoundingClientRect().top"
        )
        assert preview_top >= header_bottom - 1
        page.close()

    @pytest.mark.parametrize(
        "viewport",
        [{"width": 1440, "height": 900}, {"width": 375, "height": 667}],
        ids=["desktop", "mobile"],
    )
    def test_preview_reaches_the_bottom_of_the_viewport(
        self, browser_context, test_files, viewport
    ):
        """Regression: a fixed calc() height left an empty band under the PDF
        on desktop. The preview now ends exactly at the viewport's bottom edge,
        without making the page itself scroll."""
        ctx, url = browser_context
        page = _open_pdf(
            ctx, url, str(test_files / "sample_2page.pdf"), viewport=viewport
        )
        layout = page.evaluate("""() => ({
            bottom: document.querySelector('.pdf-preview').getBoundingClientRect().bottom,
            inner: window.innerHeight,
            scrollH: document.documentElement.scrollHeight,
        })""")
        assert abs(layout["bottom"] - layout["inner"]) <= 1, layout
        assert layout["scrollH"] <= layout["inner"], layout
        page.close()


# ---------------------------------------------------------------------------
# Rendering actually happens (not a blank canvas)
# ---------------------------------------------------------------------------


class TestPdfRenderingActuallyHappens:
    def test_first_page_canvas_is_not_blank(self, browser_context, test_files):
        ctx, url = browser_context
        page = _open_pdf(ctx, url, str(test_files / "sample_2page.pdf"))
        page.wait_for_selector(".pdf-page canvas", timeout=15000)
        # The fixture draws a black rectangle on white -> high pixel variance.
        variance = page.evaluate("""() => {
            const canvas = document.querySelector('.pdf-page canvas');
            if (!canvas) return -1;
            const g = canvas.getContext('2d');
            const { width, height } = canvas;
            const data = g.getImageData(0, 0, width, height).data;
            let min = 255, max = 0;
            // Sample the red channel across the image
            for (let i = 0; i < data.length; i += 400) {
                const v = data[i];
                if (v < min) min = v;
                if (v > max) max = v;
            }
            return max - min;
        }""")
        assert variance > 50, f"canvas looks blank (range {variance})"
        page.close()


# ---------------------------------------------------------------------------
# Zoom
# ---------------------------------------------------------------------------


class TestPdfZoom:
    def test_zoom_in_button_increases_scale(self, browser_context, test_files):
        ctx, url = browser_context
        page = _open_pdf(ctx, url, str(test_files / "sample_2page.pdf"))
        before = page.evaluate("() => window.__merlinPdfTest.scale")
        before_zoom = page.evaluate("() => window.__merlinPdfTest.zoomFactor")
        page.click(".pdf-zoom button:last-child")  # the "+" button
        page.wait_for_function(
            "(z) => window.__merlinPdfTest.zoomFactor > z",
            arg=before_zoom,
            timeout=5000,
        )
        after = page.evaluate("() => window.__merlinPdfTest.scale")
        assert after > before
        page.close()

    def test_zoom_resizes_rendered_page_synchronously(
        self, browser_context, test_files
    ):
        """Regression: on zoom, an already-rendered page's on-screen width must
        grow in the same turn (before the debounced sharp re-render). If it only
        grew after the debounce, the page would snap back to the old size for a
        few frames on pinch release."""
        ctx, url = browser_context
        page = _open_pdf(ctx, url, str(test_files / "sample_2page.pdf"))
        page.wait_for_selector(".pdf-page canvas", timeout=15000)
        before_w = page.evaluate(
            "() => document.querySelector('.pdf-page').getBoundingClientRect().width"
        )
        # Bump the zoom and read the width back immediately, without waiting for
        # the ~150ms re-render debounce.
        new_w = page.evaluate("""() => {
            document.querySelector('.pdf-zoom button:last-child').click();
            return document.querySelector('.pdf-page').getBoundingClientRect().width;
        }""")
        assert new_w > before_w + 1, (
            f"rendered page did not resize synchronously ({before_w} -> {new_w})"
        )
        page.close()

    def test_zoom_keeps_viewport_center_anchored(self, browser_context, test_files):
        """Regression: zooming must keep the vertical center of the viewport
        anchored, not let the document drift/scroll away. From a mid-document
        scroll position, the center-of-viewport fraction should stay roughly
        constant across a zoom (and must not jump back to the top)."""
        ctx, url = browser_context
        page = _open_pdf(ctx, url, str(test_files / "sample_2page.pdf"))
        page.wait_for_selector(".pdf-page canvas", timeout=15000)

        # Scroll to the middle of the document.
        page.eval_on_selector(
            ".pdf-scroll",
            "el => el.scrollTop = (el.scrollHeight - el.clientHeight) / 2",
        )
        before = page.evaluate("""() => {
            const el = document.querySelector('.pdf-scroll');
            return (el.scrollTop + el.clientHeight / 2) / el.scrollHeight;
        }""")
        # Zoom in.
        page.click(".pdf-zoom button:last-child")
        after = page.evaluate("""() => {
            const el = document.querySelector('.pdf-scroll');
            return {
                ratio: (el.scrollTop + el.clientHeight / 2) / el.scrollHeight,
                scrollTop: el.scrollTop,
            };
        }""")
        assert after["scrollTop"] > 5, "zoom jumped the document back to the top"
        assert abs(after["ratio"] - before) < 0.05, (
            f"viewport center drifted on zoom ({before:.3f} -> {after['ratio']:.3f})"
        )
        page.close()


# ---------------------------------------------------------------------------
# An edited PDF is never served from the browser cache
# ---------------------------------------------------------------------------


class TestPdfFreshness:
    def test_reopening_an_edited_pdf_shows_the_new_content(
        self, browser_context, tmp_path
    ):
        """Regression: /api/files/raw sends Last-Modified and no Cache-Control,
        so the browser cached the PDF heuristically (10% of its age) and an
        edited file kept showing its old content. An old mtime makes that
        heuristic window long; the replacement must still be fetched."""
        ctx, url = browser_context
        target = tmp_path / "edited.pdf"
        shutil.copy(FIXTURES / "sample_2page.pdf", target)
        year_ago = time.time() - 365 * 24 * 3600
        os.utime(target, (year_ago, year_ago))

        page = _open_pdf(ctx, url, str(target))
        assert page.evaluate("() => window.__merlinPdfTest.numPages") == 2

        # Replace it with a corrupt PDF: fresh content shows the fallback,
        # a cached copy would mount the old 2-page document again.
        shutil.copy(FIXTURES / "broken.pdf", target)
        page.goto(f"{url}/files{target}?test=1", wait_until="networkidle")
        page.wait_for_selector(".binary-info", timeout=15000)
        assert page.query_selector(".pdf-preview") is None
        page.close()


# ---------------------------------------------------------------------------
# Bad-file fallback
# ---------------------------------------------------------------------------


class TestPdfBadFileFallback:
    def test_corrupt_pdf_falls_back_to_binary_info(self, browser_context, test_files):
        ctx, url = browser_context
        page = ctx.new_page()
        page.goto(
            f"{url}/files{test_files / 'broken.pdf'}?test=1",
            wait_until="networkidle",
        )
        page.wait_for_selector(".binary-info", timeout=15000)
        # PDF preview must NOT be present, and a reason banner should show
        assert page.query_selector(".pdf-preview") is None
        assert page.query_selector(".binary-message") is not None
        page.close()


# ---------------------------------------------------------------------------
# Dispose on navigation (no leaked document/worker/canvas)
# ---------------------------------------------------------------------------


class TestPdfDispose:
    def test_dispose_on_in_app_navigation(self, browser_context, test_files):
        ctx, url = browser_context
        page = _open_pdf(ctx, url, str(test_files / "sample_2page.pdf"))
        assert page.evaluate("() => window.__merlinPdfTest !== null") is True

        # zzz.txt sorts after sample_2page.pdf, so the next-sibling button
        # navigates to it and should tear down the PDF context.
        page.wait_for_selector("#file-next-btn:not([disabled])", timeout=5000)
        page.click("#file-next-btn")
        page.wait_for_function(
            "() => !document.querySelector('.pdf-preview')",
            timeout=5000,
        )
        assert page.evaluate("() => window.__merlinPdfTest === null") is True
        page.close()


# ---------------------------------------------------------------------------
# Full screen (native Fullscreen API and the pseudo fallback)
# ---------------------------------------------------------------------------

FS_BTN = ".pdf-zoom .pdf-fullscreen-btn"

# Makes the browser look like iPhone Safari: no element full screen.
NO_NATIVE_FULLSCREEN = """
Object.defineProperty(Document.prototype, 'fullscreenEnabled', {get: () => false});
Object.defineProperty(Document.prototype, 'webkitFullscreenEnabled', {get: () => false});
"""

FIRST_PAGE_WIDTH = (
    "() => document.querySelector('.pdf-page').getBoundingClientRect().width"
)


CENTER_IN_PAGE = """() => {
    // Which page sits under the viewport center, and how far into it.
    const el = document.querySelector('.pdf-scroll');
    const center = el.scrollTop + el.clientHeight / 2;
    let hit = null;
    for (const p of document.querySelectorAll('.pdf-page')) {
        if (p.offsetTop <= center) hit = p;
    }
    return {
        page: hit.dataset.page,
        within: (center - hit.offsetTop) / hit.offsetHeight,
    };
}"""


def _fs_state(page):
    return page.evaluate("""() => ({
        mode: window.__merlinPdfTest && window.__merlinPdfTest.fullscreen,
        native: document.fullscreenElement === document.querySelector('.pdf-preview'),
        pseudo: !!document.querySelector('.is-pseudo-fullscreen'),
        lock: document.documentElement.classList.contains('pseudo-fullscreen-lock'),
        pressed: document.querySelector('.pdf-fullscreen-btn')?.getAttribute('aria-pressed'),
        label: document.querySelector('.pdf-fullscreen-btn')?.getAttribute('aria-label'),
        path: location.pathname,
    })""")


def _exit_fullscreen(page, how):
    if how == "button":
        page.click(FS_BTN)
    elif how == "escape":
        page.keyboard.press("Escape")
    else:  # the browser ends native full screen on its own
        page.evaluate("() => document.exitFullscreen()")
    _wait_mode(page, None)


def _wait_mode(page, mode):
    page.wait_for_function(
        "(m) => window.__merlinPdfTest && window.__merlinPdfTest.fullscreen === m",
        arg=mode,
        timeout=5000,
    )


@pytest.fixture(scope="module")
def pseudo_context(browser_context):
    """A phone-sized context where element full screen is unavailable, in the
    browser of browser_context (one sync Playwright per module)."""
    base, url = browser_context
    ctx = base.browser.new_context(
        viewport={"width": 390, "height": 844}, has_touch=True
    )
    ctx.add_init_script(NO_NATIVE_FULLSCREEN)
    yield ctx, url
    ctx.close()


class TestPdfFullscreenNative:
    def _open(self, browser_context, test_files):
        ctx, url = browser_context
        return _open_pdf(
            ctx,
            url,
            str(test_files / "sample_2page.pdf"),
            viewport={"width": 1600, "height": 900},
        )

    def test_button_enters_and_exits(self, browser_context, test_files):
        page = self._open(browser_context, test_files)
        path = page.evaluate("() => location.pathname")
        assert page.evaluate(FIRST_PAGE_WIDTH) <= 901
        state = _fs_state(page)
        assert state["mode"] is None
        assert state["pressed"] == "false"
        assert state["label"] == "Full screen"
        zoom = page.evaluate("() => window.__merlinPdfTest.zoomFactor")

        page.click(FS_BTN)
        _wait_mode(page, "native")
        state = _fs_state(page)
        assert state["native"] is True
        assert state["pseudo"] is False
        assert state["pressed"] == "true"
        assert state["label"] == "Exit full screen"
        # The 900 px cap is lifted: the page spans the screen.
        assert page.evaluate(FIRST_PAGE_WIDTH) > 900
        assert page.evaluate("() => window.__merlinPdfTest.zoomFactor") == zoom

        page.click(FS_BTN)
        _wait_mode(page, None)
        state = _fs_state(page)
        assert state["native"] is False
        assert state["pressed"] == "false"
        assert page.evaluate(FIRST_PAGE_WIDTH) <= 901
        assert state["path"] == path
        page.close()

    def test_escape_exits_and_stays_on_the_pdf(self, browser_context, test_files):
        page = self._open(browser_context, test_files)
        path = page.evaluate("() => location.pathname")
        page.click(FS_BTN)
        _wait_mode(page, "native")
        page.keyboard.press("Escape")
        _wait_mode(page, None)
        # Give a stray Escape time to reach the Files handler and navigate.
        page.wait_for_timeout(300)
        state = _fs_state(page)
        assert state["native"] is False
        assert state["path"] == path
        assert page.query_selector(".pdf-preview") is not None
        assert page.evaluate(FIRST_PAGE_WIDTH) <= 901
        page.close()

    def test_f_key_toggles(self, browser_context, test_files):
        page = self._open(browser_context, test_files)
        page.keyboard.press("f")
        _wait_mode(page, "native")
        page.keyboard.press("f")
        _wait_mode(page, None)
        assert _fs_state(page)["native"] is False
        page.close()

    def test_zoom_kept_and_working_in_full_screen(self, browser_context, test_files):
        page = self._open(browser_context, test_files)
        page.click(".pdf-zoom button:last-child")
        page.wait_for_function("() => window.__merlinPdfTest.zoomFactor > 1")
        zoom = page.evaluate("() => window.__merlinPdfTest.zoomFactor")
        page.click(FS_BTN)
        _wait_mode(page, "native")
        assert page.evaluate("() => window.__merlinPdfTest.zoomFactor") == zoom
        page.keyboard.press("-")
        page.wait_for_function("(z) => window.__merlinPdfTest.zoomFactor < z", arg=zoom)
        page.click(FS_BTN)
        _wait_mode(page, None)
        assert page.evaluate("() => window.__merlinPdfTest.zoomFactor") == 1
        page.close()

    def test_arrows_do_not_switch_file(self, browser_context, test_files):
        page = self._open(browser_context, test_files)
        path = page.evaluate("() => location.pathname")
        page.wait_for_selector("#file-next-btn:not([disabled])", timeout=5000)
        page.click(FS_BTN)
        _wait_mode(page, "native")
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowLeft")
        page.wait_for_timeout(300)
        assert page.evaluate("() => location.pathname") == path
        assert _fs_state(page)["mode"] == "native"
        page.close()

    def test_reading_position_kept(self, browser_context, test_files):
        page = self._open(browser_context, test_files)
        page.eval_on_selector(
            ".pdf-scroll",
            "el => el.scrollTop = document.querySelector('.pdf-page[data-page=\"2\"]').offsetTop",
        )
        page.wait_for_function(
            "() => document.querySelector('.pdf-counter').textContent.startsWith('2 ')"
        )
        page.click(FS_BTN)
        _wait_mode(page, "native")
        page.wait_for_timeout(100)
        assert page.text_content(".pdf-counter").startswith("2 ")
        page.click(FS_BTN)
        _wait_mode(page, None)
        page.wait_for_timeout(100)
        assert page.text_content(".pdf-counter").startswith("2 ")
        page.close()

    @pytest.mark.parametrize(
        "width,exit_by",
        [(1600, "button"), (2560, "button"), (1600, "escape"), (1600, "browser")],
    )
    def test_viewport_center_kept(self, browser_context, test_files, width, exit_by):
        """The text at the center of the viewport (where the reader reads)
        stays there across the toggle, even when the page grows a lot, and
        whatever ends full screen: the button, Escape, or the browser itself
        (a system gesture, its own UI), simulated by document.exitFullscreen."""
        ctx, url = browser_context
        page = _open_pdf(
            ctx,
            url,
            str(test_files / "sample_2page.pdf"),
            viewport={"width": width, "height": 900},
        )
        page.eval_on_selector(".pdf-scroll", "el => el.scrollTop = 600")
        before = page.evaluate(CENTER_IN_PAGE)
        page.click(FS_BTN)
        _wait_mode(page, "native")
        page.wait_for_timeout(100)
        during = page.evaluate(CENTER_IN_PAGE)
        assert during["page"] == before["page"]
        assert abs(during["within"] - before["within"]) < 0.02, (before, during)
        _exit_fullscreen(page, exit_by)
        page.wait_for_timeout(100)
        after = page.evaluate(CENTER_IN_PAGE)
        assert after["page"] == before["page"]
        assert abs(after["within"] - before["within"]) < 0.02, (before, after)
        page.close()

    @pytest.mark.parametrize("exit_by", ["button", "browser"])
    def test_horizontal_center_kept_when_zoomed(
        self, browser_context, test_files, exit_by
    ):
        """A page zoomed wider than the viewport and panned sideways comes
        back to the same column, even when the browser ends full screen."""
        page = self._open(browser_context, test_files)
        for _ in range(6):
            page.click(".pdf-zoom button:last-child")
        page.wait_for_function("() => window.__merlinPdfTest.zoomFactor >= 2.5")
        page.eval_on_selector(".pdf-scroll", "el => el.scrollLeft = 300")
        x_center = """() => {
            const el = document.querySelector('.pdf-scroll');
            return (el.scrollLeft + el.clientWidth / 2) / el.scrollWidth;
        }"""
        before = page.evaluate(x_center)
        page.click(FS_BTN)
        _wait_mode(page, "native")
        page.wait_for_timeout(100)
        _exit_fullscreen(page, exit_by)
        page.wait_for_timeout(100)
        after = page.evaluate(x_center)
        assert abs(after - before) < 0.01, (before, after)
        page.close()

    def test_leaving_the_document_leaves_full_screen(self, browser_context, test_files):
        page = self._open(browser_context, test_files)
        page.click(FS_BTN)
        _wait_mode(page, "native")
        # Back to the listing: the header button is under the full screen
        # element, so it is clicked from script.
        page.evaluate("() => document.getElementById('file-back-btn').click()")
        page.wait_for_function("() => !document.querySelector('.pdf-preview')")
        page.wait_for_function("() => !document.fullscreenElement")
        state = _fs_state(page)
        assert state["lock"] is False
        assert state["pseudo"] is False
        page.close()


class TestPdfFullscreenPseudo:
    def _open(self, pseudo_context, test_files):
        ctx, url = pseudo_context
        return _open_pdf(ctx, url, str(test_files / "sample_2page.pdf"))

    def test_covers_the_viewport_and_escape_exits(self, pseudo_context, test_files):
        page = self._open(pseudo_context, test_files)
        path = page.evaluate("() => location.pathname")
        page.click(FS_BTN)
        _wait_mode(page, "pseudo")
        state = _fs_state(page)
        assert state["native"] is False
        assert state["pseudo"] is True
        assert state["lock"] is True
        assert state["pressed"] == "true"
        rect = page.evaluate("""() => {
            const r = document.querySelector('.pdf-preview').getBoundingClientRect();
            return {x: r.x, y: r.y, w: r.width, h: r.height,
                    iw: window.innerWidth, ih: window.innerHeight};
        }""")
        assert abs(rect["x"]) <= 1 and abs(rect["y"]) <= 1, rect
        assert abs(rect["w"] - rect["iw"]) <= 1, rect
        assert abs(rect["h"] - rect["ih"]) <= 1, rect
        # Nothing of the dashboard sits on top of it.
        on_top = page.evaluate("""() => {
            const el = document.elementFromPoint(20, 20);
            return !!(el && el.closest('.pdf-preview'));
        }""")
        assert on_top is True

        page.keyboard.press("Escape")
        _wait_mode(page, None)
        page.wait_for_timeout(300)
        state = _fs_state(page)
        assert state["pseudo"] is False
        assert state["lock"] is False
        assert state["path"] == path
        assert page.query_selector(".pdf-preview") is not None
        page.close()

    def test_rejected_native_request_falls_back(self, browser_context, test_files):
        """A browser that claims support but refuses the request (permissions
        policy, no user activation) still gets the pseudo full screen."""
        ctx, url = browser_context
        page = _open_pdf(
            ctx,
            url,
            str(test_files / "sample_2page.pdf"),
            init_script=(
                "Element.prototype.requestFullscreen = function () {"
                " return Promise.reject(new TypeError('denied')); };"
            ),
        )
        page.click(FS_BTN)
        _wait_mode(page, "pseudo")
        assert _fs_state(page)["lock"] is True
        page.click(FS_BTN)
        _wait_mode(page, None)
        assert _fs_state(page)["lock"] is False
        page.close()

    @pytest.mark.parametrize("exit_by", ["button", "escape"])
    def test_viewport_center_kept(self, pseudo_context, test_files, exit_by):
        # Wide, so the page grows a lot and the short fixture has room to
        # scroll (at phone width the taller viewport clamps at the bottom).
        ctx, url = pseudo_context
        page = _open_pdf(
            ctx,
            url,
            str(test_files / "sample_2page.pdf"),
            viewport={"width": 2560, "height": 900},
        )
        page.eval_on_selector(".pdf-scroll", "el => el.scrollTop = 600")
        before = page.evaluate(CENTER_IN_PAGE)
        page.click(FS_BTN)
        _wait_mode(page, "pseudo")
        during = page.evaluate(CENTER_IN_PAGE)
        assert during["page"] == before["page"]
        assert abs(during["within"] - before["within"]) < 0.02, (before, during)
        _exit_fullscreen(page, exit_by)
        after = page.evaluate(CENTER_IN_PAGE)
        assert after["page"] == before["page"]
        assert abs(after["within"] - before["within"]) < 0.02, (before, after)
        page.close()

    def test_arrows_do_not_switch_file(self, pseudo_context, test_files):
        page = self._open(pseudo_context, test_files)
        path = page.evaluate("() => location.pathname")
        page.click(FS_BTN)
        _wait_mode(page, "pseudo")
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(300)
        assert page.evaluate("() => location.pathname") == path
        page.close()

    def test_page_is_full_width_without_cap(self, pseudo_context, test_files):
        page = self._open(pseudo_context, test_files)
        page.click(FS_BTN)
        _wait_mode(page, "pseudo")
        width = page.evaluate(FIRST_PAGE_WIDTH)
        inner = page.evaluate("() => window.innerWidth")
        assert width >= inner - 24 - 2
        page.close()

    def test_leaving_the_document_leaves_full_screen(self, pseudo_context, test_files):
        page = self._open(pseudo_context, test_files)
        page.click(FS_BTN)
        _wait_mode(page, "pseudo")
        page.evaluate("() => document.getElementById('file-back-btn').click()")
        page.wait_for_function("() => !document.querySelector('.pdf-preview')")
        state = _fs_state(page)
        assert state["lock"] is False
        assert state["pseudo"] is False
        page.close()
