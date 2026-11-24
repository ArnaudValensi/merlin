/* PDF preview (pdf.js) — module entry, exposes window.merlinPdf
 *
 * Loaded as <script type="module"> after files.js. Uses the importmap declared
 * in files.html to resolve the `pdfjs-dist` bare specifier to the vendored
 * modern ESM build. Each page is rasterised to a <canvas>, so it renders
 * identically on desktop Chrome, Android Chrome, and iOS Safari — where the
 * native <embed>/<iframe> PDF path is unreliable.
 *
 * Pages render lazily via an IntersectionObserver (and un-render out of view)
 * so a long document does not freeze a phone.
 */

import * as pdfjsLib from 'pdfjs-dist';

// The worker parses/renders off the main thread. Point it at the vendored copy
// so nothing is fetched from a CDN (offline-friendly).
pdfjsLib.GlobalWorkerOptions.workerSrc = '/static/vendor/pdfjs/pdf.worker.min.mjs';

const CMAP_URL = '/static/vendor/pdfjs/cmaps/';
const STANDARD_FONT_URL = '/static/vendor/pdfjs/standard_fonts/';

const MIN_ZOOM = 0.25;
const MAX_ZOOM = 5;
const ZOOM_STEP = 0.25;
const MAX_PAGE_CSS_WIDTH = 900; // cap fit-width on wide desktop panels
const DPR_CAP = 2; // cap retina backing-store cost
const RERENDER_DEBOUNCE_MS = 150;
const MIN_PREVIEW_HEIGHT = 320; // px, matches the CSS min-height

// Inline SVG icons for the full screen button: four outward corners to
// enter, four inward corners to exit.
const ICON_ENTER_FULLSCREEN =
    '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" ' +
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/></svg>';
const ICON_EXIT_FULLSCREEN =
    '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" ' +
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M9 4v5H4M20 9h-5V4M15 20v-5h5M4 15h5v5"/></svg>';

// Test-mode handle: enables window.__merlinPdfTest for Playwright assertions.
// Initialised to null so tests can `=== null` whether or not a PDF has mounted.
if (new URLSearchParams(window.location.search).get('test') === '1') {
    window.__merlinTestMode = true;
    window.__merlinPdfTest = null;
}

let ctx = null; // active document state, see mountDocument()

async function renderPdfPreview(info, container) {
    disposePdfContext();

    // .pdf-preview is a non-scrolling positioned shell so the counter + zoom
    // chrome stays put; the inner .pdf-scroll is the one that scrolls.
    const wrapper = document.createElement('div');
    wrapper.className = 'pdf-preview';
    container.appendChild(wrapper);

    const scrollEl = document.createElement('div');
    scrollEl.className = 'pdf-scroll';
    // Allow panning both axes (needed once zoomed wider than the viewport), but
    // reserve pinch for us — block the browser's own pinch-zoom of the page.
    scrollEl.style.touchAction = 'pan-x pan-y';
    wrapper.appendChild(scrollEl);

    const pagesEl = document.createElement('div');
    pagesEl.className = 'pdf-pages';
    scrollEl.appendChild(pagesEl);

    const counter = document.createElement('div');
    counter.className = 'pdf-counter';
    counter.textContent = '…';
    wrapper.appendChild(counter);

    const zoom = document.createElement('div');
    zoom.className = 'pdf-zoom';
    const zoomOut = document.createElement('button');
    zoomOut.type = 'button';
    zoomOut.textContent = '−'; // minus sign
    zoomOut.setAttribute('aria-label', 'Zoom out');
    const zoomIn = document.createElement('button');
    zoomIn.type = 'button';
    zoomIn.textContent = '+';
    zoomIn.setAttribute('aria-label', 'Zoom in');
    const fullscreenBtn = document.createElement('button');
    fullscreenBtn.type = 'button';
    fullscreenBtn.className = 'pdf-fullscreen-btn';
    zoom.appendChild(fullscreenBtn);
    zoom.appendChild(zoomOut);
    zoom.appendChild(zoomIn);
    wrapper.appendChild(zoom);

    let doc;
    try {
        // Versioned by mtime so an edited PDF is never served from the
        // browser's heuristic cache (the raw route sends no Cache-Control).
        const resp = await fetch(
            '/api/files/raw?path=' + encodeURIComponent(info.path) + '&v=' + info.mtime,
        );
        if (!resp.ok) {
            throw new Error('HTTP ' + resp.status);
        }
        const data = await resp.arrayBuffer();
        doc = await pdfjsLib.getDocument({
            data,
            cMapUrl: CMAP_URL,
            cMapPacked: true,
            standardFontDataUrl: STANDARD_FONT_URL,
        }).promise;
    } catch (err) {
        wrapper.remove();
        // Surface a clear message; files.js falls back to renderBinaryInfo.
        if (err && err.name === 'PasswordException') {
            throw new Error('This PDF is password protected');
        }
        throw err;
    }

    await mountDocument(wrapper, scrollEl, pagesEl, counter, zoomOut, zoomIn, fullscreenBtn, doc);
}

async function mountDocument(
    wrapper,
    scrollEl,
    pagesEl,
    counter,
    zoomOut,
    zoomIn,
    fullscreenBtn,
    doc,
) {
    const numPages = doc.numPages;

    // Read page 1 to size placeholders. Most PDFs are uniform; each page's real
    // size is corrected when it actually renders (renderPage).
    const firstPage = await doc.getPage(1);
    const unscaled = firstPage.getViewport({ scale: 1 });

    const state = {
        doc,
        wrapper,
        scrollEl,
        pagesEl,
        counter,
        fullscreenBtn,
        numPages,
        pageWidthPts: unscaled.width,
        globalAspect: unscaled.height / unscaled.width, // h / w
        zoomFactor: 1, // user zoom on top of fit-to-width
        fitScale: 1, // set by computeFitScale()
        pages: [], // {el, canvas, num, rendered, renderTask, aspect}
        observer: null,
        resizeObserver: null,
        headerObserver: null, // re-fits the height when the header wraps
        onWindowResize: null,
        rerenderTimer: null,
        scrollRaf: null,
        destroyed: false,
        // full screen: null, 'native' or 'pseudo' (see createFullscreen)
        fullscreen: null,
        fullscreenCtl: null,
        pendingAnchor: null, // reading position captured before a toggle
        // The viewport size of the last settled layout. A full screen ended
        // by the browser is only seen once the viewport has already
        // changed; the reading position is measured with this one instead.
        settled: null, // {width, height}
        onFullscreenKey: null, // capture-phase Escape while full screen is up
        // pinch state
        pinchStartDist: 0,
        pinchStartZoom: 1,
        // double-tap state
        lastTapTime: 0,
    };
    ctx = state;

    // Fill down to the bottom of the viewport. The header above can wrap
    // (narrow screens, the sibling nav arriving late), so it is measured
    // rather than guessed in a CSS calc().
    fitToViewport(state);
    state.onWindowResize = () => fitToViewport(state);
    window.addEventListener('resize', state.onWindowResize);
    const header = document.getElementById('file-header');
    if (header) {
        state.headerObserver = new ResizeObserver(() => fitToViewport(state));
        state.headerObserver.observe(header);
    }

    computeFitScale(state);

    for (let n = 1; n <= numPages; n++) {
        const pageEl = document.createElement('div');
        pageEl.className = 'pdf-page';
        pageEl.dataset.page = String(n);
        const page = {
            el: pageEl,
            canvas: null,
            num: n,
            rendered: false,
            renderTask: null,
            aspect: state.globalAspect,
        };
        sizePlaceholder(state, page);
        pagesEl.appendChild(pageEl);
        state.pages.push(page);
    }

    // Lazy render: pages within ~2 viewports render; pages outside un-render.
    state.observer = new IntersectionObserver(
        (entries) => {
            for (const entry of entries) {
                const page = state.pages[Number(entry.target.dataset.page) - 1];
                if (!page) continue;
                if (entry.isIntersecting) {
                    renderPage(state, page);
                } else {
                    unrenderPage(state, page);
                }
            }
        },
        { root: scrollEl, rootMargin: '200% 0px' },
    );
    state.pages.forEach((p) => state.observer.observe(p.el));

    // Full screen. Whichever of the wrapper's resize and fullscreenchange
    // arrives first applies the new layout (with the reading position
    // anchored); the other one then finds the state already in sync.
    state.fullscreenCtl = createFullscreen(wrapper, (mode) => onFullscreenChange(state, mode));
    renderFullscreenButton(state);
    fullscreenBtn.addEventListener('click', () => toggleFullscreen(state));

    // Re-fit on panel resize / device rotation.
    state.resizeObserver = new ResizeObserver(() => {
        if (state.fullscreenCtl.sync()) return;
        computeFitScale(state);
        relayout(state);
        settleViewport(state);
    });
    state.resizeObserver.observe(wrapper);

    settleViewport(state);

    // Page counter follows scroll.
    scrollEl.addEventListener('scroll', () => onScroll(state), { passive: true });
    updateCounter(state);

    // Zoom controls.
    zoomOut.addEventListener('click', () => applyZoom(state, -ZOOM_STEP));
    zoomIn.addEventListener('click', () => applyZoom(state, ZOOM_STEP));
    state.onKeyDown = (e) => onKeyDown(state, e);
    document.addEventListener('keydown', state.onKeyDown);
    scrollEl.addEventListener('wheel', (e) => onWheel(state, e), { passive: false });

    // Touch: pinch-to-zoom + double-tap.
    scrollEl.addEventListener('touchstart', (e) => onTouchStart(state, e), {
        passive: false,
    });
    scrollEl.addEventListener('touchmove', (e) => onTouchMove(state, e), {
        passive: false,
    });
    scrollEl.addEventListener('touchend', (e) => onTouchEnd(state, e), {
        passive: false,
    });

    updateTestHandle(state);
}

// ---------------------------------------------------------------------------
// Layout + rendering
// ---------------------------------------------------------------------------

function cssScale(state) {
    return state.fitScale * state.zoomFactor;
}

function fitToViewport(state) {
    // In full screen the wrapper is the whole screen (CSS), no measured height.
    if (state.destroyed || state.fullscreen) return;
    const top = state.wrapper.getBoundingClientRect().top + window.scrollY;
    const height = Math.max(MIN_PREVIEW_HEIGHT, Math.floor(window.innerHeight - top));
    state.wrapper.style.height = height + 'px';
}

function computeFitScale(state) {
    const avail = (state.scrollEl.clientWidth || 1) - 24; // side margins
    // The 900 px cap keeps a desktop panel readable; full screen lifts it so
    // the page takes the whole width of the screen.
    const cap = state.fullscreen ? Infinity : MAX_PAGE_CSS_WIDTH;
    const maxWidth = Math.min(Math.max(avail, 1), cap);
    state.fitScale = Math.max(0.1, maxWidth / state.pageWidthPts);
}

function sizePlaceholder(state, page) {
    // Reserve space for an unrendered page. Both dimensions are needed so the
    // IntersectionObserver and scroll height are correct before it renders.
    // Use the page's own width once known; fall back to page 1's estimate.
    const cssW = (page.widthPts || state.pageWidthPts) * cssScale(state);
    page.el.style.width = Math.floor(cssW) + 'px';
    page.el.style.height = Math.floor(cssW * page.aspect) + 'px';
}

async function renderPage(state, page) {
    if (page.rendered || state.destroyed) return;
    page.rendered = true;

    let pdfPage;
    try {
        pdfPage = await state.doc.getPage(page.num);
    } catch (err) {
        page.rendered = false;
        return;
    }
    if (state.destroyed) return;

    const css = cssScale(state);
    const dpr = Math.min(window.devicePixelRatio || 1, DPR_CAP);
    const base = pdfPage.getViewport({ scale: 1 });
    const displayVp = pdfPage.getViewport({ scale: css });
    const renderVp = pdfPage.getViewport({ scale: css * dpr });

    // Correct stored per-page metrics from the real page, and set the width.
    // Height is left to the canvas (width:100%; height:auto) so the aspect ratio
    // is preserved even when zoomed wider than the viewport — no distortion.
    page.widthPts = base.width;
    page.aspect = displayVp.height / displayVp.width;
    page.el.style.width = Math.floor(displayVp.width) + 'px';
    page.el.style.height = 'auto';

    const canvas = document.createElement('canvas');
    canvas.width = Math.floor(renderVp.width);
    canvas.height = Math.floor(renderVp.height);
    const canvasCtx = canvas.getContext('2d');
    page.canvas = canvas;
    page.el.appendChild(canvas);

    const task = pdfPage.render({ canvasContext: canvasCtx, viewport: renderVp });
    page.renderTask = task;
    try {
        await task.promise;
    } catch (err) {
        // Cancelled (navigation / zoom re-render) — allow a later re-render.
        if (err && err.name === 'RenderingCancelledException') {
            page.rendered = false;
            if (page.canvas && page.canvas.parentNode) {
                page.canvas.parentNode.removeChild(page.canvas);
            }
            page.canvas = null;
            sizePlaceholder(state, page); // restore reserved height
        }
    } finally {
        page.renderTask = null;
        updateTestHandle(state);
    }
}

function unrenderPage(state, page) {
    if (page.renderTask) {
        try {
            page.renderTask.cancel();
        } catch (e) {
            /* ignore */
        }
        page.renderTask = null;
    }
    if (page.canvas && page.canvas.parentNode) {
        page.canvas.parentNode.removeChild(page.canvas);
    }
    page.canvas = null;
    page.rendered = false;
    // Reserve the page's space again so scroll height / observer stay correct.
    sizePlaceholder(state, page);
}

// Re-size all pages to the new scale immediately, then re-render (sharpen) the
// visible ones on a debounce so a zoom drag doesn't thrash. Resizing rendered
// pages synchronously is what avoids the pinch-release flicker: the existing
// canvas (width:100%; height:auto) instantly rescales to the committed zoom in
// the same frame the transform is cleared, so there is no snap-back to the old
// size while we wait for the sharp re-render.
function relayout(state) {
    for (const page of state.pages) {
        if (page.canvas) {
            const w = (page.widthPts || state.pageWidthPts) * cssScale(state);
            page.el.style.width = Math.floor(w) + 'px';
            page.el.style.height = 'auto'; // canvas keeps the aspect
        } else {
            sizePlaceholder(state, page);
        }
    }
    if (state.rerenderTimer) clearTimeout(state.rerenderTimer);
    state.rerenderTimer = setTimeout(() => {
        state.rerenderTimer = null;
        if (state.destroyed) return;
        for (const page of state.pages) {
            if (page.canvas) {
                unrenderPage(state, page);
                renderPage(state, page);
            }
        }
    }, RERENDER_DEBOUNCE_MS);
}

// ---------------------------------------------------------------------------
// Zoom
// ---------------------------------------------------------------------------

function setZoom(state, next) {
    const clamped = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, next));
    if (Math.abs(clamped - state.zoomFactor) < 0.001) return;

    // Anchor the vertical center of the viewport so the document doesn't drift
    // under the user as the pages grow/shrink. Capture the center as a fraction
    // of the scrollable height, then restore it after the synchronous resize.
    const el = state.scrollEl;
    const prevScrollH = el.scrollHeight || 1;
    const ratio = (el.scrollTop + el.clientHeight / 2) / prevScrollH;

    state.zoomFactor = clamped;
    relayout(state); // resizes all pages synchronously, so scrollHeight is live

    const newScrollH = el.scrollHeight;
    el.scrollTop = Math.max(0, ratio * newScrollH - el.clientHeight / 2);
    updateTestHandle(state);
}

function applyZoom(state, delta) {
    setZoom(state, state.zoomFactor + delta);
}

function onKeyDown(state, e) {
    if (state.destroyed) return;
    const tag = (e.target && e.target.tagName) || '';
    if (tag === 'INPUT' || tag === 'TEXTAREA' || e.target?.isContentEditable) {
        return;
    }
    if (e.key === 'f' && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey) {
        e.preventDefault();
        toggleFullscreen(state);
    } else if (e.key === '+' || e.key === '=') {
        e.preventDefault();
        applyZoom(state, ZOOM_STEP);
    } else if (e.key === '-' || e.key === '_') {
        e.preventDefault();
        applyZoom(state, -ZOOM_STEP);
    }
}

function onWheel(state, e) {
    if (!(e.ctrlKey || e.metaKey)) return; // plain wheel = scroll
    e.preventDefault();
    applyZoom(state, e.deltaY < 0 ? ZOOM_STEP : -ZOOM_STEP);
}

// ---------------------------------------------------------------------------
// Touch: pinch-to-zoom + double-tap
// ---------------------------------------------------------------------------

function touchDist(t0, t1) {
    const dx = t0.clientX - t1.clientX;
    const dy = t0.clientY - t1.clientY;
    return Math.hypot(dx, dy);
}

function onTouchStart(state, e) {
    if (e.touches.length === 2) {
        state.pinchStartDist = touchDist(e.touches[0], e.touches[1]);
        state.pinchStartZoom = state.zoomFactor;
        // Scale the preview around the viewport's vertical center so the point
        // under the pinch stays put — and matches setZoom's center anchor, so
        // there's no jump when the gesture commits. Scroll is frozen (we
        // preventDefault two-finger moves), so this origin stays valid.
        const el = state.scrollEl;
        const originY = el.scrollTop + el.clientHeight / 2;
        state.pagesEl.style.transformOrigin = '50% ' + originY + 'px';
    } else if (e.touches.length === 1) {
        // Double-tap detection.
        const now = Date.now();
        if (now - state.lastTapTime < 300) {
            e.preventDefault();
            setZoom(state, state.zoomFactor > 1.01 ? 1 : 2);
            state.lastTapTime = 0;
        } else {
            state.lastTapTime = now;
        }
    }
}

function onTouchMove(state, e) {
    if (e.touches.length === 2 && state.pinchStartDist > 0) {
        e.preventDefault(); // block browser pinch-zoom / page scroll
        const dist = touchDist(e.touches[0], e.touches[1]);
        const ratio = dist / state.pinchStartDist;
        // Live CSS-scale for feedback; committed (re-rendered sharp) on end.
        const live = Math.min(
            MAX_ZOOM,
            Math.max(MIN_ZOOM, state.pinchStartZoom * ratio),
        );
        const rel = live / state.zoomFactor;
        // transform-origin was set at pinch start (viewport center).
        state.pagesEl.style.transform = 'scale(' + rel + ')';
        state.pendingPinchZoom = live;
    }
}

function onTouchEnd(state, e) {
    if (state.pinchStartDist > 0 && e.touches.length < 2) {
        state.pinchStartDist = 0;
        state.pagesEl.style.transform = '';
        if (state.pendingPinchZoom) {
            setZoom(state, state.pendingPinchZoom);
            state.pendingPinchZoom = 0;
        }
    }
}

// ---------------------------------------------------------------------------
// Full screen
// ---------------------------------------------------------------------------

// Full screen for one element, with no knowledge of what it shows (so it can
// move to a shared helper for other previews). Two mechanisms:
//   - native: the Fullscreen API, when the browser allows it on an element;
//   - pseudo: a class pinning the element over the viewport, plus a scroll
//     lock on the page behind it. iPhone Safari needs this one: it only lets
//     a <video> go full screen, never a <div>, and reports fullscreenEnabled
//     false. A native request that is rejected falls back to it too.
// The mode is always derived from reality (document.fullscreenElement), so a
// native full screen ended by the browser (Escape, a system gesture, its own
// UI) is seen. onChange(mode, previous) runs on every real change.
function createFullscreen(el, onChange) {
    let pseudo = false;
    let mode = null;
    let requesting = false;
    let disposed = false;

    const nativeElement = () => document.fullscreenElement || document.webkitFullscreenElement || null;
    const nativeEnabled = () => !!(document.fullscreenEnabled || document.webkitFullscreenEnabled);
    const current = () => {
        if (nativeElement() === el) return 'native';
        return pseudo ? 'pseudo' : null;
    };

    function setPseudo(on) {
        pseudo = on;
        el.classList.toggle('is-pseudo-fullscreen', on);
        document.documentElement.classList.toggle('pseudo-fullscreen-lock', on);
    }

    // Returns true when the mode changed (and onChange ran).
    function sync() {
        if (disposed) return false;
        const next = current();
        if (next === mode) return false;
        const previous = mode;
        mode = next;
        onChange(next, previous);
        return true;
    }

    function fallBackToPseudo() {
        if (disposed || !requesting) return;
        requesting = false;
        setPseudo(true);
        sync();
    }

    function onNativeChange() {
        requesting = false;
        sync();
    }

    function enter() {
        if (disposed || mode || requesting) return;
        if (nativeEnabled()) {
            const request = el.requestFullscreen || el.webkitRequestFullscreen;
            if (request) {
                requesting = true;
                let result;
                try {
                    result = request.call(el);
                } catch (e) {
                    fallBackToPseudo();
                    return;
                }
                // Modern browsers return a promise; old WebKit returns nothing
                // and reports a refusal through webkitfullscreenerror.
                if (result && typeof result.catch === 'function') {
                    result.catch(fallBackToPseudo);
                }
                return;
            }
        }
        requesting = true;
        fallBackToPseudo();
    }

    function exitNative() {
        const exitFn = document.exitFullscreen || document.webkitExitFullscreen;
        if (!exitFn) return;
        try {
            const result = exitFn.call(document);
            if (result && typeof result.catch === 'function') result.catch(() => {});
        } catch (e) {
            /* already gone */
        }
    }

    function exit() {
        if (disposed) return;
        if (pseudo) {
            setPseudo(false);
            sync();
        } else if (nativeElement() === el) {
            exitNative(); // fullscreenchange then syncs
        }
    }

    document.addEventListener('fullscreenchange', onNativeChange);
    document.addEventListener('webkitfullscreenchange', onNativeChange);
    document.addEventListener('fullscreenerror', fallBackToPseudo);
    document.addEventListener('webkitfullscreenerror', fallBackToPseudo);

    return {
        enter,
        exit,
        toggle() {
            if (mode) exit();
            else enter();
        },
        sync,
        get mode() {
            return mode;
        },
        // Leave whatever full screen is up, without calling onChange: the
        // owner is going away.
        dispose() {
            if (pseudo) setPseudo(false);
            if (nativeElement() === el) exitNative();
            disposed = true;
            mode = null;
            document.removeEventListener('fullscreenchange', onNativeChange);
            document.removeEventListener('webkitfullscreenchange', onNativeChange);
            document.removeEventListener('fullscreenerror', fallBackToPseudo);
            document.removeEventListener('webkitfullscreenerror', fallBackToPseudo);
        },
    };
}

function toggleFullscreen(state) {
    if (state.destroyed || !state.fullscreenCtl) return;
    // Capture the reading position now, before the browser resizes anything.
    state.pendingAnchor = captureAnchor(state);
    state.fullscreenCtl.toggle();
}

function onFullscreenChange(state, mode) {
    if (state.destroyed) return;
    // An exit we did not start (the browser's Escape, a system gesture) has
    // no pending anchor: measure it against the viewport as it was.
    const anchor = state.pendingAnchor || captureAnchor(state, state.settled);
    state.pendingAnchor = null;
    state.fullscreen = mode;

    // While full screen is up, Escape belongs to it: a capture listener on
    // document consumes it before the Files handler (which would go to the
    // parent directory) can see it.
    if (mode && !state.onFullscreenKey) {
        state.onFullscreenKey = (e) => {
            if (e.key !== 'Escape') return;
            e.preventDefault();
            e.stopPropagation();
            state.pendingAnchor = captureAnchor(state);
            if (state.fullscreenCtl) state.fullscreenCtl.exit();
        };
        document.addEventListener('keydown', state.onFullscreenKey, true);
    } else if (!mode && state.onFullscreenKey) {
        document.removeEventListener('keydown', state.onFullscreenKey, true);
        state.onFullscreenKey = null;
    }

    if (mode) {
        state.wrapper.style.height = '';
    } else {
        fitToViewport(state);
    }
    computeFitScale(state);
    relayout(state);
    restoreAnchor(state, anchor);
    settleViewport(state);
    renderFullscreenButton(state);
    updateCounter(state);
    updateTestHandle(state);
}

function renderFullscreenButton(state) {
    const on = !!state.fullscreen;
    const btn = state.fullscreenBtn;
    btn.innerHTML = on ? ICON_EXIT_FULLSCREEN : ICON_ENTER_FULLSCREEN;
    btn.setAttribute('aria-label', on ? 'Exit full screen' : 'Full screen');
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    btn.title = on ? 'Exit full screen (Esc)' : 'Full screen (F)';
}

// The reading position, independent of the scale: the point at the vertical
// center of the viewport (where the reader reads, as setZoom anchors it),
// held as the page under it and how far into that page it is. Unlike a
// fraction of scrollHeight, this stays exact when the page sizes change but
// the gaps between pages do not, and the viewport height changes too.
function settleViewport(state) {
    state.settled = { width: state.scrollEl.clientWidth, height: state.scrollEl.clientHeight };
}

// viewport: the size to measure the center with, the live one by default.
function captureAnchor(state, viewport) {
    const el = state.scrollEl;
    const viewWidth = (viewport && viewport.width) || el.clientWidth;
    const viewHeight = (viewport && viewport.height) || el.clientHeight;
    const center = el.scrollTop + viewHeight / 2;
    let page = state.pages[0];
    for (const p of state.pages) {
        if (p.el.offsetTop <= center) page = p;
        else break;
    }
    if (!page) return null;
    const height = page.el.offsetHeight || 1;
    const offset = center - page.el.offsetTop;
    return {
        page,
        // Inside the page: a fraction of its height. In the gap below it (or
        // above the first page): pixels, since gaps do not scale.
        within: offset >= 0 && offset <= height ? offset / height : null,
        below: offset - height,
        offset,
        // Horizontal center as a fraction, for a page zoomed wider than the
        // viewport.
        x: (el.scrollLeft + viewWidth / 2) / (el.scrollWidth || 1),
    };
}

function restoreAnchor(state, anchor) {
    if (!anchor) return;
    const el = state.scrollEl;
    const top = anchor.page.el.offsetTop;
    const height = anchor.page.el.offsetHeight;
    let center;
    if (anchor.within !== null) center = top + anchor.within * height;
    else if (anchor.offset < 0) center = top + anchor.offset;
    else center = top + height + anchor.below;
    el.scrollTop = Math.max(0, center - el.clientHeight / 2);
    el.scrollLeft = Math.max(0, anchor.x * el.scrollWidth - el.clientWidth / 2);
}

function isFullscreen() {
    return !!(ctx && ctx.fullscreen);
}

// ---------------------------------------------------------------------------
// Page counter
// ---------------------------------------------------------------------------

function onScroll(state) {
    if (state.scrollRaf) return;
    state.scrollRaf = requestAnimationFrame(() => {
        state.scrollRaf = null;
        updateCounter(state);
    });
}

function updateCounter(state) {
    // The current page is the last one whose top is at or above the viewport top.
    const top = state.scrollEl.scrollTop;
    let current = 1;
    for (const page of state.pages) {
        if (page.el.offsetTop - 16 <= top) {
            current = page.num;
        } else {
            break;
        }
    }
    state.counter.textContent = current + ' / ' + state.numPages;
}

// ---------------------------------------------------------------------------
// Test handle + dispose
// ---------------------------------------------------------------------------

function updateTestHandle(state) {
    if (!window.__merlinTestMode) return;
    window.__merlinPdfTest = {
        numPages: state.numPages,
        get renderedPageCount() {
            return state.pages.filter((p) => p.canvas).length;
        },
        get scale() {
            return cssScale(state);
        },
        get zoomFactor() {
            return state.zoomFactor;
        },
        get fullscreen() {
            return state.fullscreen;
        },
    };
}

function disposePdfContext() {
    if (!ctx) return;
    const state = ctx;
    state.destroyed = true;
    try {
        if (state.observer) state.observer.disconnect();
        if (state.resizeObserver) state.resizeObserver.disconnect();
        if (state.headerObserver) state.headerObserver.disconnect();
        if (state.onWindowResize) {
            window.removeEventListener('resize', state.onWindowResize);
        }
        if (state.rerenderTimer) clearTimeout(state.rerenderTimer);
        if (state.scrollRaf) cancelAnimationFrame(state.scrollRaf);
        if (state.onKeyDown) {
            document.removeEventListener('keydown', state.onKeyDown);
        }
        // Leaving the document always leaves full screen: no stuck overlay,
        // scroll lock or native full screen on the listing.
        if (state.onFullscreenKey) {
            document.removeEventListener('keydown', state.onFullscreenKey, true);
        }
        if (state.fullscreenCtl) state.fullscreenCtl.dispose();
        for (const page of state.pages) {
            if (page.renderTask) {
                try {
                    page.renderTask.cancel();
                } catch (e) {
                    /* ignore */
                }
            }
        }
        if (state.doc) {
            state.doc.destroy();
        }
        if (state.wrapper && state.wrapper.parentNode) {
            state.wrapper.parentNode.removeChild(state.wrapper);
        }
    } finally {
        ctx = null;
        if (window.__merlinTestMode) {
            window.__merlinPdfTest = null;
        }
    }
}

// Expose to non-module files.js
window.merlinPdf = {
    renderPdfPreview,
    disposePdfContext,
    // files.js asks this before treating Escape and the arrow keys as its own
    // (going to the parent, switching to a sibling file).
    isFullscreen,
};
