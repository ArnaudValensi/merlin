/* Shared markdown rendering: the Files page and the exported pages.

   One renderer, two hosts. MerlinMarkdown.render(markdown, host) parses the
   markdown with marked (the Files page configuration, character for
   character), resolves every image and link through the host, renders the
   mermaid fences and the .mmd images, highlights the code with hljs and wires
   the in-page anchors. It returns the .markdown-body element, not attached.

   The host:
     resolveImage(src)         -> {url, mmd} or null (cut). `mmd` is falsy for
                                  a plain image, else the key mermaidSource reads.
     resolveLink(href)         -> {href, internal} or null (cut). `internal`
                                  is set on the link as data-internal and makes
                                  a click call onInternalLink.
     mermaidSource(image)      -> Promise of the .mmd text (or null) for the
                                  {url, mmd} that resolveImage returned.
     mermaidUrl                -> URL of mermaid.min.js, loaded on first need.
     onInternalLink(event, internal)
     prepare(root)             -> optional, runs on the parsed DOM first.
     finalize(root)            -> optional, runs last, before the return.

   The parse happens in an inert document, so no image starts loading before
   its host decided where it points. The pure helpers (classifyHref,
   resolvePath, headingId...) are exported for node tests. */

const MerlinMarkdown = (() => {
    'use strict';

    // ---------------------------------------------------------------------------
    // Pure helpers
    // ---------------------------------------------------------------------------

    // The heading id of the Files page: lowercase, word characters, spaces and
    // dashes kept, spaces to dashes, dashes collapsed and trimmed.
    function headingId(raw) {
        return raw.toLowerCase().replace(/[^\w\s-]/g, '').replace(/\s+/g, '-').replace(/-+/g, '-').replace(/^-|-$/g, '');
    }

    // 'anchor' (#...), 'external' (http, https, mailto), 'local' otherwise.
    function classifyHref(href) {
        if (href.startsWith('#')) return 'anchor';
        if (/^https?:\/\//.test(href) || href.startsWith('mailto:')) return 'external';
        return 'local';
    }

    // 'external' (http, https, data:) stays as written, 'local' goes to the host.
    function classifySrc(src) {
        if (/^https?:\/\//.test(src) || src.startsWith('data:')) return 'external';
        return 'local';
    }

    function dirname(filePath) {
        const idx = filePath.lastIndexOf('/');
        return idx > 0 ? filePath.slice(0, idx) : '/';
    }

    // Join a relative reference onto an absolute directory, `.` and `..`
    // collapsed. An absolute reference is returned unchanged.
    function resolvePath(dir, relative) {
        if (relative.startsWith('/')) return relative;
        if (relative.startsWith('./')) relative = relative.slice(2);
        const parts = dir.split('/').filter(Boolean);
        const relParts = relative.split('/');
        for (const part of relParts) {
            if (part === '..') parts.pop();
            else if (part && part !== '.') parts.push(part);
        }
        return '/' + parts.join('/');
    }

    function isMarkdown(name) {
        const lower = name.toLowerCase();
        return lower.endsWith('.md') || lower.endsWith('.markdown');
    }

    function isMermaidFile(name) {
        return name.toLowerCase().endsWith('.mmd');
    }

    // ---------------------------------------------------------------------------
    // marked configuration
    // ---------------------------------------------------------------------------

    let markedConfigured = false;

    function configureMarked() {
        if (markedConfigured || typeof marked === 'undefined') return;
        markedConfigured = true;
        marked.setOptions({ gfm: true, breaks: false });
        const renderer = new marked.Renderer();
        renderer.heading = function({ tokens, depth }) {
            const text = this.parser.parseInline(tokens);
            const raw = tokens.map(t => t.raw || t.text || '').join('');
            const id = headingId(raw);
            return '<h' + depth + ' id="' + id + '">' + text + '</h' + depth + '>\n';
        };
        marked.use({ renderer });
    }

    function available() {
        return typeof marked !== 'undefined';
    }

    // ---------------------------------------------------------------------------
    // Mermaid
    // ---------------------------------------------------------------------------

    let mermaidLoading = null;

    const MERMAID_FONT_FAMILY = 'Geist Mono';
    const MERMAID_FONT = "'" + MERMAID_FONT_FAMILY + "', monospace";
    const FONT_WAIT_MS = 5000;

    let diagramFontsLoading = null;

    // Mermaid sizes each box from its label measured as it draws. A web font
    // is only fetched once text uses it (document.fonts.ready does not wait
    // for that), so a diagram drawn first measured its labels in the fallback
    // monospace, narrower than Geist Mono: once Geist arrived the labels
    // overflowed their boxes and were clipped. Every Geist Mono face the page
    // declares is loaded before the first diagram, whatever characters and
    // weights its labels use (an entity code such as #322; only becomes a
    // latin-ext character inside mermaid). Once per page: every diagram shares
    // the one promise. Each face settles, loaded or failed (a failed face
    // leaves mermaid measuring with what there is), and the wait is bounded by
    // FONT_WAIT_MS. A face that arrives later does not redraw the diagrams.
    function geistMonoFaces() {
        const fonts = document.fonts;
        const faces = [];
        if (!fonts || typeof fonts.forEach !== 'function') return faces;
        fonts.forEach(face => {
            // Chromium reports the family as written, quotes included.
            const family = String(face.family).trim().replace(/^(["'])(.*)\1$/, '$2');
            if (family === MERMAID_FONT_FAMILY) faces.push(face);
        });
        return faces;
    }

    function loadDiagramFonts() {
        if (diagramFontsLoading) return diagramFontsLoading;
        const faces = geistMonoFaces();
        // No face declared (yet): nothing to wait for. Not remembered, so a
        // stylesheet that declares them later is still seen by the next diagram.
        if (!faces.length) return Promise.resolve();
        let timer = null;
        const late = new Promise(resolve => { timer = setTimeout(resolve, FONT_WAIT_MS); });
        const settled = Promise.allSettled(faces.map(face => {
            try { return face.load(); } catch (err) { return Promise.reject(err); }
        })).then(() => clearTimeout(timer));
        diagramFontsLoading = Promise.race([settled, late]);
        return diagramFontsLoading;
    }

    function loadMermaid(url) {
        if (typeof mermaid !== 'undefined') return Promise.resolve();
        if (mermaidLoading) return mermaidLoading;

        mermaidLoading = new Promise((resolve, reject) => {
            const script = document.createElement('script');
            script.src = url;
            script.onload = () => {
                mermaid.initialize({
                    startOnLoad: false,
                    theme: 'dark',
                    themeVariables: {
                        darkMode: true,
                        background: '#1a1d27',
                        primaryColor: '#2a2e3d',
                        primaryTextColor: '#e4e6ed',
                        primaryBorderColor: '#2e3347',
                        lineColor: '#8b8fa3',
                        secondaryColor: '#222633',
                        tertiaryColor: '#2a2e3d',
                    },
                    fontFamily: MERMAID_FONT,
                });
                resolve();
            };
            script.onerror = () => {
                mermaidLoading = null;
                reject(new Error('Failed to load mermaid.js'));
            };
            document.head.appendChild(script);
        });
        return mermaidLoading;
    }

    let mermaidIdCounter = 0;

    // Replace `placeholder` with the rendered diagram, or with the error block
    // and the source when mermaid fails. The placeholder's classes carry over.
    async function renderMermaidBlock(placeholder, code, mermaidUrl) {
        const doc = placeholder.ownerDocument;
        const extraClass = placeholder.className || '';
        const id = 'mermaid-' + (++mermaidIdCounter);
        try {
            const fontsReady = loadDiagramFonts();
            await loadMermaid(mermaidUrl);
            await fontsReady;
            const { svg } = await mermaid.render(id, code);
            const wrapper = doc.createElement('div');
            wrapper.className = ('mermaid-diagram ' + extraClass).trim();
            wrapper.innerHTML = svg;
            placeholder.replaceWith(wrapper);
        } catch (err) {
            // A failed parse leaves mermaid's error diagram in its temporary
            // element at the end of the page body: the error block says it.
            const leftover = document.getElementById('d' + id);
            if (leftover) leftover.remove();
            const pre = doc.createElement('pre');
            pre.className = ('mermaid-error ' + extraClass).trim();
            const errMsg = doc.createElement('div');
            errMsg.className = 'mermaid-error-msg';
            errMsg.textContent = 'Mermaid rendering failed';
            pre.appendChild(errMsg);
            const codeEl = doc.createElement('code');
            codeEl.textContent = code;
            pre.appendChild(codeEl);
            placeholder.replaceWith(pre);
        }
    }

    // ---------------------------------------------------------------------------
    // Render
    // ---------------------------------------------------------------------------

    // Replace an element by its children. Moved one by one into a fragment:
    // spreading the child list into a call would hit the engine's argument
    // limit on a large element.
    function unwrap(el) {
        const frag = el.ownerDocument.createDocumentFragment();
        while (el.firstChild) frag.appendChild(el.firstChild);
        el.replaceWith(frag);
    }

    function cutImage(img) {
        const alt = img.getAttribute('alt') || '';
        if (!alt) { img.remove(); return; }
        const span = img.ownerDocument.createElement('span');
        span.className = 'export-cut';
        span.textContent = alt;
        img.replaceWith(span);
    }

    async function render(markdown, host) {
        configureMarked();
        const html = marked.parse(markdown);

        // Parse in an inert document: nothing loads until the nodes are adopted
        // into the page, after the host has resolved them.
        const inert = document.implementation.createHTMLDocument('');
        const root = inert.createElement('div');
        root.className = 'markdown-body';
        root.innerHTML = html;

        if (host.prepare) host.prepare(root);

        const mmdImages = [];
        root.querySelectorAll('img[src]').forEach(img => {
            const src = img.getAttribute('src');
            if (!src || classifySrc(src) === 'external') return;
            const resolved = host.resolveImage(src);
            if (!resolved) { cutImage(img); return; }
            img.setAttribute('src', resolved.url);
            if (resolved.mmd) mmdImages.push({ img, image: resolved });
        });

        root.querySelectorAll('a[href]').forEach(link => {
            const href = link.getAttribute('href');
            if (!href) return;
            const kind = classifyHref(href);
            if (kind === 'anchor') return;
            if (kind === 'external') {
                link.setAttribute('target', '_blank');
                link.setAttribute('rel', 'noopener');
                return;
            }
            const resolved = host.resolveLink(href);
            if (!resolved) { unwrap(link); return; }
            link.setAttribute('href', resolved.href);
            if (resolved.internal !== null && resolved.internal !== undefined) {
                link.setAttribute('data-internal', resolved.internal);
            }
        });

        const mermaidBlocks = root.querySelectorAll('pre code.language-mermaid');
        for (const block of mermaidBlocks) {
            const code = block.textContent;
            const pre = block.closest('pre');
            await renderMermaidBlock(pre, code, host.mermaidUrl);
        }

        for (const { img, image } of mmdImages) {
            // The .mmd image never reaches the page as an <img>: it is a
            // placeholder until its diagram replaces it.
            img.removeAttribute('src');
            const source = await host.mermaidSource(image);
            if (source) {
                await renderMermaidBlock(img, source, host.mermaidUrl);
            } else {
                img.setAttribute('src', image.url);
            }
        }

        if (typeof hljs !== 'undefined') {
            root.querySelectorAll('pre code').forEach(block => {
                if (!block.classList.contains('language-mermaid')) {
                    hljs.highlightElement(block);
                }
            });
        }

        if (host.finalize) host.finalize(root);

        // Adopt the parsed root itself, in one move whatever the number of
        // nodes (spreading them into append() overflows on a long document).
        const container = document.adoptNode(root);

        container.querySelectorAll('a[data-internal]').forEach(link => {
            link.addEventListener('click', (e) => {
                if (host.onInternalLink) host.onInternalLink(e, link.getAttribute('data-internal'));
            });
        });

        container.querySelectorAll('a[href^="#"]').forEach(link => {
            link.addEventListener('click', (e) => {
                e.preventDefault();
                const id = link.getAttribute('href').slice(1);
                if (!id) return;
                const el = container.querySelector('#' + CSS.escape(id));
                if (el) el.scrollIntoView({ behavior: 'smooth' });
            });
        });

        if (host.viewer !== false) viewer.wire(container);

        return container;
    }

    // ---------------------------------------------------------------------------
    // Viewer: an image or a diagram of the document, full screen, with
    // previous and next (MerlinMarkdown.viewer)
    // ---------------------------------------------------------------------------

    const viewer = (() => {
        // Icons smaller than this in both natural dimensions do not open.
        const MIN_SIZE = 48;
        // The thresholds of the Files page's attachSwipeNavigation.
        const SWIPE_MIN_X = 60;
        const SWIPE_MAX_Y = 50;
        const SWIPE_MAX_MS = 500;
        const HISTORY_KEY = 'merlinImageViewer';

        // -- Pure parts (node tests) --------------------------------------------

        // May a candidate open? `d` describes it:
        //   {kind: 'image' | 'diagram' | 'cut' | 'error' | 'other', inLink,
        //    complete, naturalWidth, naturalHeight}
        // An image inside a link follows the link; a failed image (complete
        // with no width) and an icon (under MIN_SIZE both ways) stay put. An
        // image still loading opens: its size is not known yet.
        function isViewable(d) {
            if (!d || d.inLink) return false;
            if (d.kind === 'diagram') return true;
            if (d.kind !== 'image') return false;
            if (!d.naturalWidth) return !d.complete;
            return !(d.naturalWidth < MIN_SIZE && d.naturalHeight < MIN_SIZE);
        }

        // Previous and next stop at the ends.
        function stepIndex(index, delta, length) {
            if (length <= 0) return -1;
            return Math.max(0, Math.min(length - 1, index + delta));
        }

        // The history bookkeeping behind consumePopstate. The viewer pushes one
        // entry on open; `book` remembers enough to tell which popstate is its
        // own:
        //   open          {href, connected()} while the viewer is up
        //   last          the same for the viewer that closed last
        //   awaitingBack  the href its own history.back() returns to, or null
        //   onViewerEntry whether the current entry is a viewer entry
        function createBook() {
            return { open: null, last: null, awaitingBack: null, onViewerEntry: false };
        }

        function bookOpened(book, href, connected, pushed) {
            book.open = { href, connected };
            book.awaitingBack = null;
            if (pushed) book.onViewerEntry = true;
        }

        // Closed by the button, Escape or the backdrop. Returns whether the
        // caller must call history.back() to consume the viewer's entry.
        function bookClosedByUi(book, currentState) {
            const session = book.open;
            book.open = null;
            book.last = session;
            if (!session || !book.onViewerEntry || !(currentState && currentState[HISTORY_KEY])) return false;
            book.awaitingBack = session.href;
            return true;
        }

        // Closed because the document went away: history is left alone.
        function bookClosedAway(book) {
            book.last = book.open;
            book.open = null;
        }

        // A popstate landed on (state, href). Returns {consume, close}:
        // consume when it is the viewer's own (the host must not route), close
        // when the open viewer must close (the back gesture).
        function bookPopstate(book, state, href) {
            const onViewerEntry = !!(state && state[HISTORY_KEY]);
            const wasOnViewerEntry = book.onViewerEntry;
            book.onViewerEntry = onViewerEntry;
            if (book.awaitingBack !== null) {
                const expected = book.awaitingBack;
                book.awaitingBack = null;
                if (href === expected) return { consume: true, close: false };
            }
            if (book.open) {
                const session = book.open;
                book.open = null;
                book.last = session;
                // A jump of several entries to another URL closes the viewer
                // and is the host's to route.
                return { consume: href === session.href, close: true };
            }
            const last = book.last;
            if (last && href === last.href && (onViewerEntry || wasOnViewerEntry) && last.connected()) {
                // A forward onto a stale viewer entry, or the back off it: the
                // document on screen is the one at this URL already.
                return { consume: true, close: false };
            }
            return { consume: false, close: false };
        }

        // -- The DOM ------------------------------------------------------------

        const CANDIDATES = 'img, .mermaid-diagram, .export-cut, .mermaid-error';

        function describe(el) {
            const cls = el.classList;
            if (cls.contains('mermaid-diagram')) return { kind: 'diagram', inLink: !!el.closest('a[href]') };
            if (cls.contains('export-cut')) return { kind: 'cut' };
            if (cls.contains('mermaid-error')) return { kind: 'error' };
            if (el.localName !== 'img' || !el.getAttribute('src')) return { kind: 'other' };
            return {
                kind: 'image',
                inLink: !!el.closest('a[href]'),
                complete: el.complete,
                naturalWidth: el.naturalWidth,
                naturalHeight: el.naturalHeight,
            };
        }

        // Images and diagrams of a document, in document order; an <img> in a
        // diagram's label is part of the diagram.
        function candidates(container) {
            return Array.from(container.querySelectorAll(CANDIDATES))
                .filter(el => !(el.parentElement && el.parentElement.closest('.mermaid-diagram')));
        }

        function sequence(container) {
            return candidates(container).filter(el => isViewable(describe(el)));
        }

        // On screen: in the page and not hidden (the Files page hides its file
        // view when it shows a directory, the document stays in the DOM).
        function shown(el) {
            return el.isConnected && el.getClientRects().length > 0;
        }

        function isDiagram(el) {
            return el.classList.contains('mermaid-diagram');
        }

        function itemLabel(el) {
            if (isDiagram(el)) return 'Diagram';
            return el.getAttribute('alt') || 'Image';
        }

        function mark(el) {
            el.classList.add('md-viewable');
            el.setAttribute('tabindex', '0');
            el.setAttribute('role', 'button');
            const alt = isDiagram(el) ? '' : (el.getAttribute('alt') || '');
            el.setAttribute('aria-label', isDiagram(el) ? 'Open diagram' : (alt ? 'Open image: ' + alt : 'Open image'));
        }

        function unmark(el) {
            el.classList.remove('md-viewable');
            el.removeAttribute('tabindex');
            el.removeAttribute('role');
            el.removeAttribute('aria-label');
        }

        // An image found tiny or broken once it loaded loses its button role:
        // the same in both hosts, since both load the same image. The check
        // runs again on load and on error, whatever the image looked like at
        // render time: Safari on iOS reports an image parsed in another
        // document and just adopted as complete with no width before its load
        // has even started, and an image dropped then would stay closed for
        // good once its load lands.
        function watchImage(img) {
            const check = () => { if (isViewable(describe(img))) mark(img); else unmark(img); };
            check();
            if (img.complete && img.naturalWidth) return;
            img.addEventListener('load', check);
            img.addEventListener('error', check);
        }

        // The item a click lands on: a marked one, or an image or a diagram
        // the render-time marks missed, judged on the live DOM.
        function clickedItem(container, target) {
            if (!target.closest) return null;
            const marked = target.closest('.md-viewable');
            if (marked) return container.contains(marked) ? marked : null;
            const el = target.closest('img, .mermaid-diagram');
            if (!el || !container.contains(el)) return null;
            if (el.parentElement && el.parentElement.closest('.mermaid-diagram')) return null;
            if (!isViewable(describe(el))) return null;
            mark(el);
            return el;
        }

        function modified(e) {
            return e.ctrlKey || e.metaKey || e.shiftKey || e.altKey;
        }

        // Render time: the attributes go on every image and diagram that can
        // open; the click decides on the live DOM.
        function wire(container) {
            candidates(container).forEach(el => {
                const d = describe(el);
                if (d.inLink || (d.kind !== 'image' && d.kind !== 'diagram')) return;
                mark(el);
                if (d.kind === 'image') watchImage(el);
            });
            container.addEventListener('click', (e) => {
                if (e.defaultPrevented || e.button !== 0 || modified(e)) return;
                const item = clickedItem(container, e.target);
                if (!item) return;
                // A link drawn inside a diagram keeps its click.
                if (e.target.closest('a[href]')) return;
                if (!isViewable(describe(item))) return;
                e.preventDefault();
                open(container, item);
            });
            container.addEventListener('keydown', (e) => {
                if (e.key !== 'Enter' && e.key !== ' ') return;
                if (modified(e)) return;
                const item = e.target;
                if (!item.classList || !item.classList.contains('md-viewable')) return;
                if (!isViewable(describe(item))) return;
                e.preventDefault();
                open(container, item);
            });
        }

        // -- The overlay --------------------------------------------------------

        const ICONS = {
            close: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
            prev: '<path d="m15 18-6-6 6-6"/>',
            next: '<path d="m9 18 6-6-6-6"/>',
            original: '<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
        };

        function icon(name) {
            return '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"'
                + ' stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
                + ICONS[name] + '</svg>';
        }

        function button(cls, label, iconName) {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'md-viewer-btn ' + cls;
            b.setAttribute('aria-label', label);
            b.title = label;
            b.innerHTML = icon(iconName);
            return b;
        }

        const book = createBook();
        let session = null;
        let captionIds = 0;

        function buildOverlay() {
            const overlay = document.createElement('div');
            overlay.className = 'md-viewer';
            overlay.setAttribute('role', 'dialog');
            overlay.setAttribute('aria-modal', 'true');

            const bar = document.createElement('div');
            bar.className = 'md-viewer-bar';
            const counter = document.createElement('span');
            counter.className = 'md-viewer-counter';
            counter.setAttribute('aria-live', 'polite');
            const caption = document.createElement('span');
            caption.className = 'md-viewer-caption';
            caption.id = 'md-viewer-caption-' + (++captionIds);
            overlay.setAttribute('aria-labelledby', caption.id);
            const original = document.createElement('a');
            original.className = 'md-viewer-btn md-viewer-original';
            original.target = '_blank';
            original.rel = 'noopener';
            original.setAttribute('aria-label', 'Open original');
            original.innerHTML = icon('original') + '<span class="md-viewer-original-text">Open original</span>';
            const close = button('md-viewer-close', 'Close', 'close');
            bar.append(counter, caption, original, close);

            const body = document.createElement('div');
            body.className = 'md-viewer-body';
            const stage = document.createElement('div');
            stage.className = 'md-viewer-stage';
            const prev = button('md-viewer-prev', 'Previous', 'prev');
            const next = button('md-viewer-next', 'Next', 'next');
            body.append(stage, prev, next);

            overlay.append(bar, body);
            return { overlay, counter, caption, original, close, stage, prev, next };
        }

        // A diagram's clone is sized to the stage, its aspect kept: mermaid
        // sets width 100% and an inline max-width, both replaced.
        function fitDiagram(svg, stage) {
            const cs = getComputedStyle(stage);
            const w = stage.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
            const h = stage.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
            const vb = svg.viewBox && svg.viewBox.baseVal;
            let vw = vb && vb.width;
            let vh = vb && vb.height;
            if (!vw || !vh) {
                const source = session && session.items[session.index];
                const rect = source ? source.getBoundingClientRect() : { width: 1, height: 1 };
                vw = rect.width || 1;
                vh = rect.height || 1;
            }
            const scale = Math.max(0, Math.min(w / vw, h / vh));
            svg.style.maxWidth = 'none';
            svg.style.maxHeight = 'none';
            svg.style.width = Math.floor(vw * scale) + 'px';
            svg.style.height = Math.floor(vh * scale) + 'px';
        }

        function show(index) {
            const s = session;
            s.index = index;
            const item = s.items[index];
            const ui = s.ui;
            ui.stage.replaceChildren();
            let shown;
            if (isDiagram(item)) {
                const svg = item.querySelector('svg');
                shown = svg ? svg.cloneNode(true) : document.createElement('div');
                shown.removeAttribute('width');
                shown.removeAttribute('height');
                ui.original.hidden = true;
                ui.original.removeAttribute('href');
            } else {
                // Only the URL the rendered image already shows: the viewer
                // resolves nothing (in an export, it has passed the guard).
                shown = document.createElement('img');
                const url = item.currentSrc || item.src;
                shown.setAttribute('src', url);
                shown.setAttribute('alt', item.getAttribute('alt') || '');
                // A browser refuses to open a data: URL in a tab: no link then.
                const openable = !/^data:/i.test(url);
                ui.original.hidden = !openable;
                if (openable) ui.original.href = url; else ui.original.removeAttribute('href');
            }
            shown.classList.add('md-viewer-item');
            ui.stage.appendChild(shown);
            if (isDiagram(item) && shown.localName === 'svg') fitDiagram(shown, ui.stage);

            ui.caption.textContent = itemLabel(item);
            const many = s.items.length > 1;
            ui.counter.hidden = !many;
            ui.counter.textContent = many ? (index + 1) + ' / ' + s.items.length : '';
            ui.prev.hidden = !many;
            ui.next.hidden = !many;
            ui.prev.disabled = index === 0;
            ui.next.disabled = index === s.items.length - 1;
        }

        function move(delta) {
            if (!session) return;
            const index = stepIndex(session.index, delta, session.items.length);
            if (index === session.index) return;
            show(index);
            // An arrow that just reached its end is disabled: focus stays in
            // the dialog, on the close button.
            const active = document.activeElement;
            if (!active || active.disabled || !session.ui.overlay.contains(active)) {
                session.ui.close.focus({ preventScroll: true });
            }
        }

        function focusables() {
            const ui = session.ui;
            return [ui.original, ui.close, ui.prev, ui.next]
                .filter(el => !el.hidden && !el.disabled && (el.localName !== 'a' || el.hasAttribute('href')));
        }

        // Capture phase on window: these keys never reach a host's own handler
        // (the Files page's Escape to the parent, its arrows to the sibling).
        // Every Escape and arrow is stopped, whatever its modifiers (the Files
        // handler acts on Shift+Arrow); only the plain arrow moves and only the
        // plain keys are prevented, so Alt+Left stays the browser's back. The
        // listener outlives a close until the popstate of the viewer's own
        // history.back() has landed: a second Escape in between must not reach
        // the host either.
        function onKeydown(e) {
            const arrow = e.key === 'ArrowLeft' || e.key === 'ArrowRight';
            if (!session) {
                if (book.awaitingBack !== null && (arrow || e.key === 'Escape')) {
                    e.stopPropagation();
                    if (!modified(e)) e.preventDefault();
                }
                return;
            }
            if (e.key === 'Escape') {
                e.preventDefault(); e.stopPropagation();
                close('ui');
            } else if (arrow) {
                e.stopPropagation();
                if (modified(e)) return;
                e.preventDefault();
                move(e.key === 'ArrowLeft' ? -1 : 1);
            } else if (e.key === 'Tab') {
                e.preventDefault(); e.stopPropagation();
                const list = focusables();
                if (!list.length) return;
                const at = list.indexOf(document.activeElement);
                const step = e.shiftKey ? -1 : 1;
                const nextIndex = at === -1 ? 0 : (at + step + list.length) % list.length;
                list[nextIndex].focus();
            }
        }

        function onResize() {
            if (!session) return;
            const svg = session.ui.stage.querySelector('svg.md-viewer-item');
            if (svg) fitDiagram(svg, session.ui.stage);
        }

        function attachTouch(s) {
            let startX = 0, startY = 0, startTime = 0, tracking = false;
            s.ui.overlay.addEventListener('touchstart', (e) => {
                if (e.touches.length !== 1) { tracking = false; return; }
                startX = e.touches[0].clientX;
                startY = e.touches[0].clientY;
                startTime = Date.now();
                tracking = true;
            }, { passive: true });
            s.ui.overlay.addEventListener('touchend', (e) => {
                if (!tracking || e.changedTouches.length !== 1) return;
                tracking = false;
                const dx = e.changedTouches[0].clientX - startX;
                const dy = e.changedTouches[0].clientY - startY;
                if (Date.now() - startTime > SWIPE_MAX_MS) return;
                if (Math.abs(dx) < SWIPE_MIN_X || Math.abs(dy) > SWIPE_MAX_Y) return;
                move(dx < 0 ? 1 : -1);
            }, { passive: true });
        }

        function open(container, item) {
            if (session || book.awaitingBack !== null) return false;
            const items = sequence(container);
            const index = items.indexOf(item);
            if (index === -1) return false;

            const ui = buildOverlay();
            const s = {
                container, items, index, ui, opener: item,
                scrollX: window.scrollX, scrollY: window.scrollY,
                observer: null,
            };
            session = s;

            let pushed = false;
            try {
                history.pushState({ [HISTORY_KEY]: true }, '', window.location.href);
                pushed = true;
            } catch (_e) { /* a page that cannot push keeps no entry */ }
            bookOpened(book, window.location.href, () => shown(container), pushed);

            ui.close.addEventListener('click', () => close('ui'));
            ui.prev.addEventListener('click', () => move(-1));
            ui.next.addEventListener('click', () => move(1));
            // A tap beside the item and the controls closes; on the item it
            // does nothing.
            ui.overlay.addEventListener('click', (e) => {
                if (e.target === ui.overlay || e.target === ui.stage || e.target.classList.contains('md-viewer-body')
                    || e.target.classList.contains('md-viewer-bar')) {
                    close('ui');
                }
            });
            attachTouch(s);

            document.documentElement.classList.add('md-viewer-lock');
            document.body.appendChild(ui.overlay);
            window.addEventListener('keydown', onKeydown, true);
            window.addEventListener('resize', onResize);
            show(index);
            ui.close.focus({ preventScroll: true });

            // The document leaving the screen (a host navigation: removed, or
            // its view hidden) closes the viewer without touching history.
            s.observer = new MutationObserver(() => {
                if (session === s && !shown(container)) close('away');
            });
            s.observer.observe(document.body, {
                childList: true, subtree: true, attributes: true, attributeFilter: ['style', 'class', 'hidden'],
            });
            return true;
        }

        // how: 'ui' (button, Escape, backdrop: consumes the entry),
        // 'popstate' (the entry is gone already), 'away' (history untouched).
        function close(how) {
            const s = session;
            if (!s) return;
            session = null;
            s.observer.disconnect();
            window.removeEventListener('resize', onResize);
            s.ui.overlay.remove();
            document.documentElement.classList.remove('md-viewer-lock');
            if (how === 'away') {
                // The host shows something else now: its scroll is its own.
                bookClosedAway(book);
                window.removeEventListener('keydown', onKeydown, true);
                return;
            }
            window.scrollTo(s.scrollX, s.scrollY);
            if (how === 'ui' && bookClosedByUi(book, history.state)) {
                history.back();
                // Should the traversal never land, the keys go back to the host.
                setTimeout(() => {
                    if (!session && book.awaitingBack !== null) {
                        book.awaitingBack = null;
                        window.removeEventListener('keydown', onKeydown, true);
                    }
                }, 2000);
            } else {
                window.removeEventListener('keydown', onKeydown, true);
            }
            if (s.opener.isConnected) s.opener.focus({ preventScroll: true });
        }

        // True for every popstate the viewer caused or answered: the host's
        // router returns at once. Safe to call several times for one event.
        const answered = new WeakMap();
        function consumePopstate(event) {
            if (event && answered.has(event)) return answered.get(event);
            const verdict = bookPopstate(book, event ? event.state : null, window.location.href);
            if (verdict.close && session) close('popstate');
            if (!session && book.awaitingBack === null) window.removeEventListener('keydown', onKeydown, true);
            if (event) answered.set(event, verdict.consume);
            return verdict.consume;
        }

        if (typeof window !== 'undefined' && window.addEventListener) {
            window.addEventListener('popstate', consumePopstate);
            window.addEventListener('pagehide', () => { if (session) close('away'); });
        }

        return {
            bookClosedAway,
            bookClosedByUi,
            bookOpened,
            bookPopstate,
            close: () => close('ui'),
            consumePopstate,
            createBook,
            describe,
            isOpen: () => !!session,
            isViewable,
            open,
            sequence,
            stepIndex,
            watchImage,
            clickedItem,
            wire,
        };
    })();

    return {
        available,
        classifyHref,
        classifySrc,
        configureMarked,
        dirname,
        headingId,
        isMarkdown,
        isMermaidFile,
        loadMermaid,
        render,
        renderMermaidBlock,
        resolvePath,
        viewer,
    };
})();

if (typeof window !== 'undefined') {
    window.MerlinMarkdown = MerlinMarkdown;
}

if (typeof module !== 'undefined' && module.exports) {
    module.exports = MerlinMarkdown;
}
