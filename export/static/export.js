/* The export host of the shared markdown renderer (merlin export md).

   An exported page carries its markdown in <script id="merlin-export-page">
   and renders it in the browser with MerlinMarkdown, exactly as the Files
   page does. This host is the manifest guard: every reference of the
   rendered markdown is resolved against window.MERLIN_EXPORT_MANIFEST (the
   files the export wrote, by source site path) and is linked only when its
   target is in it. Anything else is cut: a link keeps its text, an image
   becomes its alt text, any other element loses the attribute. The Python
   walk and this renderer can disagree on an edge case (a reference link, raw
   HTML, a link in code): the guard is what makes sure an exported page never
   points to a file that was not exported.

   External links (http, https, mailto) and pure anchors pass; for loading
   attributes, http(s) and data: pass. Absolute and ~ paths are looked up in
   the page's aliases (what the Python walk resolved them to). A relative
   path is percent-decoded, its query dropped and its fragment kept, and
   resolved against the page's source directory; one that climbs above the
   site root is cut.

   The pure helpers are exported for node tests (tests/js/export.test.js). */

const MerlinExport = (() => {
    'use strict';

    // ---------------------------------------------------------------------------
    // Pure helpers
    // ---------------------------------------------------------------------------

    // Percent-decoding that never throws: a malformed sequence stays as written.
    function decodeLenient(text) {
        try {
            return decodeURIComponent(text);
        } catch (_e) {
            return text.replace(/(?:%[0-9a-fA-F]{2})+/g, (run) => {
                try { return decodeURIComponent(run); } catch (_e2) { return run; }
            });
        }
    }

    // {path, query, fragment} of a reference: the fragment after the first
    // '#', the query after the first '?' before it.
    function splitRef(ref) {
        let fragment = '';
        const hash = ref.indexOf('#');
        if (hash !== -1) { fragment = ref.slice(hash); ref = ref.slice(0, hash); }
        let query = '';
        const q = ref.indexOf('?');
        if (q !== -1) { query = ref.slice(q); ref = ref.slice(0, q); }
        return { path: ref, query, fragment };
    }

    function siteDir(sitePath) {
        const idx = sitePath.lastIndexOf('/');
        return idx === -1 ? '' : sitePath.slice(0, idx);
    }

    // Join a relative path onto a site directory, `.` and `..` collapsed.
    // null when it climbs above the site root: never clamped, so a `..` too
    // many can never land on a manifest key by accident.
    function joinSitePath(dir, relative) {
        const parts = dir ? dir.split('/') : [];
        for (const part of relative.split('/')) {
            if (part === '' || part === '.') continue;
            if (part === '..') {
                if (!parts.length) return null;
                parts.pop();
            } else {
                parts.push(part);
            }
        }
        return parts.length ? parts.join('/') : null;
    }

    function encodePath(path) {
        return path.split('/').map((seg) => (seg === '..' ? seg : encodeURIComponent(seg))).join('/');
    }

    // The relative URL from one output path of the site to another,
    // percent-encoded per segment.
    function relativeUrl(fromOutput, toOutput) {
        const from = fromOutput.split('/').slice(0, -1);
        const to = toOutput.split('/');
        let common = 0;
        while (common < from.length && common < to.length - 1 && from[common] === to[common]) common++;
        const up = from.slice(common).map(() => '..');
        return encodePath(up.concat(to.slice(common)).join('/'));
    }

    // Where merlin-assets/ is seen from a page.
    function assetsUrl(output) {
        return '../'.repeat(output.split('/').length - 1) + 'merlin-assets/';
    }

    const SCHEME = /^[a-zA-Z][a-zA-Z0-9+.-]*:/;

    // What a URL parser strips before reading a reference: C0 controls and
    // spaces at both ends, tabs and newlines anywhere. Nothing more (not
    // U+00A0 or U+FEFF, which String.trim() would strip), so the guard reads a
    // reference exactly as the browser will.
    function urlStrip(ref) {
        return String(ref).replace(/^[\u0000-\u0020]+|[\u0000-\u0020]+$/g, '').replace(/[\t\n\r]/g, '');
    }

    // Resolve one reference of a page.
    //   kind: 'link' (href...) or 'load' (src, poster, data...)
    //   ctx:  {files: manifest files, aliases, sitePath, output}
    // Returns {pass: true} (left as written), {url, sitePath} (linked to an
    // exported file), or null (cut).
    function resolveRef(ref, kind, ctx) {
        const raw = urlStrip(ref);
        if (!raw) return { pass: true };
        if (raw.startsWith('#')) return { pass: true };
        if (/^https?:\/\//i.test(raw)) return { pass: true };
        if (kind === 'link' && /^mailto:/i.test(raw)) return { pass: true };
        if (kind === 'load' && /^data:/i.test(raw)) return { pass: true };
        if (raw.startsWith('//') || SCHEME.test(raw)) return null;
        const { path, fragment } = splitRef(raw);
        const decoded = decodeLenient(path);
        if (!decoded) return { pass: true };
        let target;
        if (decoded.startsWith('/') || decoded.startsWith('~')) {
            const aliases = ctx.aliases || {};
            target = Object.prototype.hasOwnProperty.call(aliases, decoded) ? aliases[decoded] : null;
        } else {
            target = joinSitePath(siteDir(ctx.sitePath), decoded);
        }
        if (target === null || !Object.prototype.hasOwnProperty.call(ctx.files, target)) return null;
        return { url: relativeUrl(ctx.output, ctx.files[target]) + fragment, sitePath: target };
    }

    // A srcset is "url descriptor, url descriptor...": each candidate goes
    // through the guard; null when none is left.
    function guardSrcset(value, ctx) {
        const kept = [];
        for (const candidate of value.split(',')) {
            const trimmed = candidate.trim();
            if (!trimmed) continue;
            const [url, ...descriptor] = trimmed.split(/\s+/);
            const resolved = resolveRef(url, 'load', ctx);
            if (!resolved) continue;
            kept.push([resolved.pass ? url : resolved.url, ...descriptor].join(' '));
        }
        return kept.length ? kept.join(', ') : null;
    }

    // CSS that can load something: a url() to anything but the page itself
    // (`url(#id)` is how SVG points to its own markers and gradients),
    // image-set(), image(), src(), cross-fade(), element(), @import, or a
    // backslash (a CSS escape can spell any of them).
    function cssCanLoad(text) {
        if (/image-set\s*\(|image\s*\(|src\s*\(|cross-fade\s*\(|element\s*\(|@import|\\/i.test(text)) return true;
        const re = /url\s*\(\s*['"]?\s*([^'")\s]*)/gi;
        let m;
        while ((m = re.exec(text)) !== null) {
            if (!m[1].startsWith('#')) return true;
        }
        return false;
    }

    // An SVG presentation attribute (`fill`, `mask`, `cursor`...) is read as
    // CSS: the same test.
    function attrLoadsUrl(value) {
        return cssCanLoad(value);
    }

    // An SVG animation that sets a URL attribute (`<set attributeName="href"
    // to="x">`) would point its parent anywhere: removed whole.
    function animatesUrl(el) {
        if (!/^(set|animate|animatemotion|animatetransform|animatecolor)$/i.test(el.localName)) return false;
        const name = (el.getAttribute('attributeName') || '').trim().toLowerCase().replace(/^xlink:/, '');
        return name === 'href' || name === 'src';
    }

    // Attributes that are plain text, never read as a URL or as CSS.
    function isTextAttribute(name) {
        return /^(alt|title|class|id|lang|dir|role|name|aria-.*|data-.*)$/.test(name);
    }

    // ---------------------------------------------------------------------------
    // The DOM guard
    // ---------------------------------------------------------------------------

    const LINK_ATTRS = new Set(['href', 'action', 'formaction']);
    // Removed whatever they hold: `srcdoc` is a document of its own, `ping`
    // a list of URLs the browser calls on a click.
    const REMOVED_ATTRS = new Set(['srcdoc', 'ping']);
    const LOAD_ATTRS = new Set([
        'src', 'poster', 'data', 'background', 'lowsrc', 'dynsrc', 'codebase', 'archive', 'manifest', 'icon',
    ]);
    const REMOVED_ELEMENTS = 'base, link, meta, script';

    // Guard every element of a tree. On the parsed markdown (prepare), the
    // renderer then hands every `img[src]` and `a[href]` to the host
    // (resolveImage, resolveLink), so with `leaveToRenderer` those two are
    // left to it: the same selectors, run on the same tree right after this.
    // On what mermaid produced (finalize), every attribute is guarded.
    function guardTree(root, ctx, leaveToRenderer) {
        root.querySelectorAll(REMOVED_ELEMENTS).forEach((el) => el.remove());
        root.querySelectorAll('style').forEach((el) => {
            if (cssCanLoad(el.textContent)) el.remove();
        });
        root.querySelectorAll('*').forEach((el) => {
            if (animatesUrl(el)) { el.remove(); return; }
            let handledByRenderer = null;
            if (leaveToRenderer) {
                handledByRenderer = (el.matches('img[src]') && 'src') || (el.matches('a[href]') && 'href') || null;
            }
            for (const attr of Array.from(el.attributes)) {
                const name = attr.localName.toLowerCase();
                if (attr.namespaceURI === null && name === handledByRenderer) continue;
                guardAttribute(el, attr, name, ctx);
            }
        });
    }

    // `href` links on <a> and <area> (HTML or SVG); on any other element
    // (<image>, <use>, <feImage>...) it loads, and a `data:` image passes
    // there, as in an <img src>: mermaid draws its C4 person icons that way.
    function attributeKind(el, name) {
        if (name === 'href') return /^(a|area)$/i.test(el.localName) ? 'link' : 'load';
        if (LINK_ATTRS.has(name)) return 'link';
        return LOAD_ATTRS.has(name) ? 'load' : null;
    }

    function guardAttribute(el, attr, name, ctx) {
        const value = attr.value;
        if (REMOVED_ATTRS.has(name)) { el.removeAttributeNode(attr); return; }
        if (name === 'style') {
            if (cssCanLoad(value)) el.removeAttributeNode(attr);
            return;
        }
        if (name === 'srcset' || name === 'imagesrcset') {
            const kept = guardSrcset(value, ctx);
            if (kept === null) el.removeAttributeNode(attr); else attr.value = kept;
            return;
        }
        const kind = attributeKind(el, name);
        if (kind === null) {
            if (!isTextAttribute(name) && attrLoadsUrl(value)) el.removeAttributeNode(attr);
            return;
        }
        const resolved = resolveRef(value, kind, ctx);
        if (!resolved) el.removeAttributeNode(attr);
        else if (!resolved.pass) attr.value = resolved.url;
    }

    // ---------------------------------------------------------------------------
    // The host
    // ---------------------------------------------------------------------------

    function makeHost(page, files) {
        const ctx = { files, aliases: page.aliases || {}, sitePath: page.path, output: page.output };
        const mmd = page.mmd || {};
        return {
            mermaidUrl: assetsUrl(page.output) + 'mermaid.min.js',
            prepare(root) { guardTree(root, ctx, true); },
            // Mermaid's markup carries the author's URLs (a `click` link, an
            // image node, an <img> in a label): guarded before the adoption.
            finalize(root) {
                root.querySelectorAll('.mermaid-diagram').forEach((diagram) => guardTree(diagram, ctx, false));
            },
            resolveImage(src) {
                const resolved = resolveRef(src, 'load', ctx);
                if (!resolved) return null;
                if (resolved.pass) return { url: src, mmd: null };
                const isMmd = resolved.sitePath.toLowerCase().endsWith('.mmd');
                return { url: resolved.url, mmd: isMmd ? resolved.sitePath : null };
            },
            resolveLink(href) {
                const resolved = resolveRef(href, 'link', ctx);
                if (!resolved) return null;
                return { href: resolved.pass ? href : resolved.url, internal: null };
            },
            mermaidSource(image) {
                const has = Object.prototype.hasOwnProperty.call(mmd, image.mmd);
                return Promise.resolve(has ? mmd[image.mmd] : null);
            },
            onInternalLink() {},
        };
    }

    // ---------------------------------------------------------------------------
    // Boot
    // ---------------------------------------------------------------------------

    // Mermaid renders in the live page (it measures text), in a temporary
    // element of the body: an <img> in a label or the <image> of an image
    // node would load there, before the DOM guard sees the diagram. While
    // mermaid.render runs, a <base href="about:blank"> makes every relative
    // URL unresolvable, so nothing loads; the diagram then lands in the inert
    // document, where finalize guards it before it is adopted. Mermaid also
    // loads a node's image itself (`new Image(); img.src = ...`): every
    // Image() goes through the guard and resolves against the page's own
    // URL, a target outside the manifest becoming an empty image so the
    // diagram still renders.
    const EMPTY_IMAGE = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';

    function guardMermaidRender(instance) {
        if (!instance || typeof instance.render !== 'function' || instance.render.merlinGuarded) return instance;
        const render = instance.render;
        const guarded = async function (...args) {
            const base = document.createElement('base');
            base.setAttribute('href', 'about:blank');
            document.head.prepend(base);
            try {
                return await render.apply(this, args);
            } finally {
                base.remove();
            }
        };
        guarded.merlinGuarded = true;
        try { instance.render = guarded; } catch (_e) { /* left as is */ }
        return instance;
    }

    // mermaid.min.js publishes itself with `globalThis.mermaid = ...`: its
    // render is guarded as it arrives.
    function installMermaidGuard() {
        let instance = window.mermaid;
        Object.defineProperty(window, 'mermaid', {
            configurable: true,
            get() { return instance; },
            set(value) { instance = guardMermaidRender(value); },
        });
        if (instance) guardMermaidRender(instance);
    }

    function installImageGuard(ctx) {
        const NativeImage = window.Image;
        const native = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
        function GuardedImage(width, height) {
            const img = arguments.length > 1 ? new NativeImage(width, height)
                : (arguments.length ? new NativeImage(width) : new NativeImage());
            Object.defineProperty(img, 'src', {
                configurable: true,
                get() { return native.get.call(img); },
                set(value) {
                    const resolved = resolveRef(value, 'load', ctx);
                    const target = !resolved ? EMPTY_IMAGE : (resolved.pass ? urlStrip(value) : resolved.url);
                    native.set.call(img, new URL(target, document.URL).href);
                },
            });
            return img;
        }
        GuardedImage.prototype = NativeImage.prototype;
        window.Image = GuardedImage;
    }

    function scrollToHash(container) {
        const id = decodeLenient(window.location.hash.slice(1));
        if (!id) return;
        const el = container.querySelector('#' + CSS.escape(id));
        if (el) el.scrollIntoView();
    }

    function showError(frame, message) {
        const div = document.createElement('div');
        div.className = 'export-error';
        div.textContent = message;
        frame.appendChild(div);
    }

    async function boot() {
        const frame = document.getElementById('export-content');
        const dataEl = document.getElementById('merlin-export-page');
        if (!frame || !dataEl) return;
        if (typeof MerlinMarkdown === 'undefined' || !MerlinMarkdown.available()) {
            showError(frame, 'The renderer did not load (merlin-assets/ is missing).');
            return;
        }
        const page = JSON.parse(dataEl.textContent);
        const manifest = window.MERLIN_EXPORT_MANIFEST || { files: {} };
        const files = manifest.files || {};
        installImageGuard({ files, aliases: page.aliases || {}, sitePath: page.path, output: page.output });
        installMermaidGuard();
        const body = await MerlinMarkdown.render(page.markdown, makeHost(page, files));
        frame.appendChild(body);
        document.documentElement.setAttribute('data-rendered', 'true');
        scrollToHash(body);
    }

    return {
        animatesUrl,
        assetsUrl,
        attributeKind,
        boot,
        attrLoadsUrl,
        cssCanLoad,
        decodeLenient,
        guardSrcset,
        guardTree,
        joinSitePath,
        makeHost,
        relativeUrl,
        resolveRef,
        splitRef,
        urlStrip,
    };
})();

if (typeof window !== 'undefined') {
    window.MerlinExport = MerlinExport;
    if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', () => { MerlinExport.boot(); });
        } else {
            MerlinExport.boot();
        }
    }
}

if (typeof module !== 'undefined' && module.exports) {
    module.exports = MerlinExport;
}
