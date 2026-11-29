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
                    fontFamily: "'Geist Mono', monospace",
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
            await loadMermaid(mermaidUrl);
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

        return container;
    }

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
    };
})();

if (typeof window !== 'undefined') {
    window.MerlinMarkdown = MerlinMarkdown;
}

if (typeof module !== 'undefined' && module.exports) {
    module.exports = MerlinMarkdown;
}
