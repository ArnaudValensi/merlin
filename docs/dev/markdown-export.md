# Markdown export (contributor reference)

`merlin export md` writes markdown documents as a static site rendered like
the Files page. User guide and the stable JSON interface:
[`docs/export.md`](../export.md). This page is how it works and why.

```
export/
├── cli.py              # merlin export md: arguments, usage errors, printing
├── plan.py             # build_plan(): the walk, the boundary, output names, Plan.to_json()/to_text()
├── site.py             # write_site(plan, out): pages, files, index.html, merlin-assets/
├── assets.py           # the renderer assets copied into merlin-assets/
├── templates/
│   ├── page.html       # an exported page (Jinja2)
│   └── index.html      # the redirect to the entry
└── static/
    ├── export.js       # the export host of the shared renderer: the manifest guard
    └── export.css      # the page frame
files/static/
├── markdown-render.js  # the shared renderer (window.MerlinMarkdown), Files page and export
└── markdown-render.css # every .markdown-body and mermaid rule
static/theme.css        # the colour tokens, one definition
```

`export` is a delegated core command (`DELEGATED_COMMANDS` in `cli.py`,
`CORE_COMMANDS` in `ext_commands.py`); `export/cli.py` has its own parser
with `main(argv, prog)`.

## Two halves, and why the manifest exists

The **walk is Python, at export time** (`plan.py`): it decides what goes.
The **rendering is JavaScript, in the browser** (`markdown-render.js`): it
draws the page exactly as the Files page does. Two parsers (markdown-it-py
and marked) can disagree on an edge case: a reference link, raw HTML, a
link in a code span, an HTML attribute the walk does not read (`srcset`,
`poster`...), a Mermaid `click`. The walk could miss a reference the
browser renders.

So the export writes `merlin-assets/manifest.js`, the list of every file it
wrote (`{"files": {source site path: output path}}`), and the page's host
checks **every reference of the rendered DOM** against it. Whatever the
walk missed is cut at render time instead of becoming a dead link or a
request for a file that was never exported. The guarantee rests on the
guard, not on the walk being perfect.

## The walk (`plan.py`)

`build_plan(documents, follow, exclude, include, cwd)` returns a `Plan`.

- **Extraction**: markdown-it-py, CommonMark plus the GFM table and
  strikethrough rules, with `validateLink` opened so `javascript:` and
  `file:` reach the walk and are cut by name. Targets come from
  `link_open` `href`, `image` `src` (its children, the alt text, are not
  walked) and every `src`/`href` of raw HTML, read with `html.parser` as a
  browser reads it (quoted values, comments, and the text of `script`,
  `style`, `textarea`... are not tags; the raw text state carries across
  inline HTML tokens). A `mermaid` fence or a `.mmd` image marks the page as
  needing mermaid.
- **The boundary**: `git rev-parse --show-toplevel` from the entry's real
  directory (`GIT_DIR` and friends unset). A directory between a target and
  the root that holds a `.git` is another repository (a submodule). The
  repository's own `.git` is outside. `git check-ignore --stdin -z`, once
  per document for its new candidates, never `--no-index` (it respects the
  index: a tracked file is never ignored). No repository: the entry's
  directory. Identity and the boundary use `os.path.realpath`.
- **Order of decisions** for a reference: kept (anchor, `http(s)`,
  `mailto:`, images `data:`), `unsupported_link`, explicit (a named
  document or an include: always in), `missing`, `directory`, `excluded`,
  the boundary, then images in, markdown followed or `not_followed`, the
  rest `not_markdown`. The last two are settled after the whole walk, so a
  file that went in anyway (`[![x](a.png)](a.png)`) is not cut. A target
  cut twice in one document is listed once.
- **Output names** (`_assign_outputs`): the site root is the common
  directory of the sources; per directory, top down, names reserved at the
  root (`merlin-assets`, `index.html` unless the entry takes it), then
  unrenamed entries, then renamed ones and pages, each taking the first
  free candidate (`a.html`, `a.md.html`; `x_posts`; `name-2.ext`).
- **Per page**: `body` (frontmatter removed), `title`, `mermaid`, `mmd`
  (the site paths of its `.mmd` images) and `aliases` (its absolute and
  `~` targets, as the decoded strings Python read, to the source site path,
  only when exported: the browser cannot resolve those alone).

## The site (`site.py`)

`write_site(plan, out)` refuses a file or a non-empty `out` (`SiteError`),
creates every file exclusively (`open(..., "xb")`), and writes:

- each page from `templates/page.html`: the frame, the stylesheets and
  scripts by a relative `merlin-assets/` prefix, and a
  `<script type="application/json" id="merlin-export-page">` holding
  `{version, path, output, markdown, mmd, aliases}`. `inline_json` escapes
  `<`, `>`, `&`, U+2028 and U+2029, so `</script>` in a document cannot
  close the block;
- every other file as it is;
- `index.html`, a `<meta http-equiv="refresh">` and a link, when the entry
  is not itself `index.html`;
- `merlin-assets/`: `assets.renderer_assets(plan.mermaid)` copied from
  `paths.app_dir()` (an installed Merlin exports as a checkout does; only
  the four Geist faces, never the Nerd Font), then `manifest.js`.

No printing and no argument parsing in `plan.py` or `site.py`: a route can
call them.

## The shared renderer and its host seam

`MerlinMarkdown.render(markdown, host)` (`files/static/markdown-render.js`)
holds the marked configuration (GFM, `breaks: false`, the heading ids),
parses into an **inert document** (nothing loads until the nodes are
adopted), resolves references, renders mermaid fences and `.mmd` images,
highlights code, wires in-page anchors, and returns the `.markdown-body`
element. The host:

| Member | Files page (`filesMarkdownHost`, `files.js`) | Export (`export.js`) |
|---|---|---|
| `resolveImage(src)` | `/api/files/raw?path=` | the manifest guard, `null` cuts |
| `resolveLink(href)` | the file browser URL, `data-internal` | the manifest guard, `null` cuts |
| `mermaidSource(image)` | `/api/files/content` | the page's inlined `mmd` |
| `mermaidUrl` | `/static/vendor/mermaid.min.js` | `merlin-assets/mermaid.min.js` |
| `onInternalLink` | SPA navigation | nothing (plain links) |
| `prepare(root)` | none | the guard over the parsed markdown |
| `finalize(root)` | none | the guard over what mermaid drew |

Every diagram (a fence, a `.mmd` image, a `.mmd` file opened in Files)
goes through `renderMermaidBlock`, which waits for the Geist Mono fonts
first (`loadDiagramFonts`). Mermaid sizes each box from its label measured
as it draws, and a web font is only fetched once text uses it: drawn
before, the labels were measured in the narrower fallback monospace and
clipped once Geist arrived. So every Geist Mono face the page declares in
`document.fonts` is loaded (`face.load()`), whatever the diagram's text:
each weight (400, 500, 700) in its latin and latin-ext subsets, since a
label's characters can come from entity codes (`#322;` is `ł`) that only
mermaid decodes. The wait happens once per page, shared by every diagram.
Each face settles, loaded or failed (`Promise.allSettled`): a face that
fails does not end the wait for the others, and leaves mermaid measuring
with what there is. The wait is bounded by 5 s, its timer cleared once the
faces settle, so a document with many diagrams waits that bound once. A
face slower than the bound does not redraw the diagrams. The page must
declare the faces (`geist-fonts.css`) in a stylesheet read before the
first diagram renders; a page that declares none renders at once (and the
next diagram looks again). The page must also be read as UTF-8 (every
Merlin page is): mermaid decodes those entity codes with literal non-ASCII
characters in its source.

The vendored `static/vendor/mermaid.min.js` is npm `mermaid@11.13.0`
(`package/dist/mermaid.min.js`) with one patch, named by a comment at its
top. Mermaid wraps an HTML label only when its measured width equals the
wrapping width (200 px) exactly (`X.width===Y` in `addHtmlSpan`); on a
screen scaled by 133 % or 175 % the measure is a hair off, the label stays
on one line and its box clips it. The patch makes that one comparison
`Math.abs(X.width-Y)<1`; nothing else differs from upstream. Mermaid 12
still compares exactly (upstream issues #7794, #8608, #6982; unmerged PRs
#7338, #8233, #8242).

The file is written by a command, never by hand:

```bash
uv run scripts.py vendor-mermaid 11.13.0
```

`tools/vendor_mermaid.py` downloads the npm tarball of that version
(standard library only), finds the comparison by a pattern anchored on what
follows it (the label's `display: table` style), which matches both shapes
seen upstream (11.13 `d.width===r&&(l.style(...`, 12.x
`k.width===o?(g.style(...`), patches it, prepends the header and writes the
file. It prints the version, the upstream sha256 and the written file's
sha256. To upgrade, run it with the new version, run the diagram tests
(`tests/e2e/test_markdown_render_module.py`) and commit the file. When the
pattern matches zero times or several, the command exits 1 and writes
nothing: the upstream code changed, so a person reads the new `addHtmlSpan`
and updates the pattern (and its fixtures in
`tests/unit/test_vendored_mermaid.py`), or drops the patch if upstream
fixed the comparison. That test checks the vendored file through the
tool's own patterns: patched exactly once, no exact comparison left, the
header present.

A `null` from `resolveImage` or `resolveLink` cuts: a link is replaced by
its children, an image by `<span class="export-cut">` with its alt text.
The CSS is `markdown-render.css`; `files.css` and `export.css` hold no
`.markdown-body` rule. The tokens are `static/theme.css`, linked before
`dashboard.css` by every dashboard page and copied into every export.

### The image viewer (`MerlinMarkdown.viewer`)

`render()` wires a full-screen viewer on the container it returns, for
both hosts, unless the host passes `viewer: false` (none does today). It
lives in `markdown-render.js` and `markdown-render.css` only, so the
export's asset list did not change.

- **What opens.** At render time every image with a `src` not inside a
  link, and every `.mermaid-diagram`, gets `class="md-viewable"`,
  `tabindex="0"`, `role="button"` and an `aria-label`; an image that loads
  under 48 px both ways or fails loses them again. The check runs again
  on every `load` and `error`, not only once: Safari on iOS reports an
  image just adopted from the parsing document as complete with no width
  before its load starts, and judging it then would drop it for good. The
  click decides on the live DOM with the pure `isViewable(describe(el))`,
  an image or a diagram the marks missed included, and the sequence
  (every eligible item, document order) is computed at open. The export
  parity test sees these attributes in both hosts.
- **Keys.** While open, one `keydown` listener on `window` in the
  **capture** phase stops Escape and the arrows (whatever their
  modifiers) and Tab, so a host's own handler never sees them: the Files
  page's Escape to the parent and arrows to the sibling stay silent. The
  planned PDF full screen uses the same seam. The listener outlives a
  close until the popstate of the viewer's own `history.back()` lands.
- **History.** Opening pushes `{merlinImageViewer: true}` at the same URL;
  closing by the button, Escape or the backdrop calls `history.back()`.
  `MerlinMarkdown.viewer.consumePopstate(event)` returns `true` for every
  popstate the viewer caused or answered (its own back, the back gesture
  that closed it, a forward onto a stale viewer entry and the back off it,
  while that document is still shown). The module listens itself; the
  Files page's `popstate` listener calls it first and returns on `true`,
  so `routeFromUrl` never re-renders the document under the reader. The
  verdict is memoised per event. The export has no router and needs
  nothing.
- **Away.** While open, a `MutationObserver` closes the viewer, history
  untouched, when the document leaves the screen: removed, or hidden (the
  Files page hides its file view to show a directory, the document stays
  in the DOM). "Shown" is connected and with a client rect.
- **The page behind** is locked (`html.md-viewer-lock`, overflow hidden)
  and its scroll restored on close; focus goes to the close button and
  back to the opener.
- **No URL resolution.** An image is shown by a new
  `document.createElement('img')` carrying the rendered image's
  `currentSrc || src`, never through `new Image()`, which the export
  guards: everything the viewer shows has passed the host already.
- **A diagram is cloned, not imaged.** Its SVG is cloned into the overlay
  and sized from its viewBox. As an `<img>`, an SVG cannot load the Geist
  Mono font and the labels reflow and clip; the clone keeps mermaid's
  id-scoped `<style>` working, since an id selector matches both nodes.
  The clone goes on each move and on close.

Tests: `tests/js/markdown-viewer.test.js` (eligibility, steps, the history
bookkeeping), `tests/e2e/test_markdown_viewer.py` (Files page and an
export, Chromium and Firefox, touch through CDP on Chromium).

## The guard (`export.js`)

`resolveRef(ref, kind, ctx)` reads a reference as a URL parser does
(`urlStrip`: C0 controls and spaces at the ends, tabs and newlines
anywhere). Empty and `#...` pass; `http(s)://` passes; `mailto:` passes on
links, `data:` on loads. `//host` and any other scheme are cut. Otherwise
the query is dropped and the fragment kept, the path percent-decoded; an
absolute or `~` path is looked up in the page's aliases only; a relative
one is joined onto the page's source directory, and a `..` past the site
root is cut, never clamped. The result is linked, as a relative URL from
the page's output encoded per segment, **only when it is a manifest key**.

`guardTree` runs in `prepare` on the parsed markdown, before the renderer
hands every `img[src]` and `a[href]` to `resolveImage`/`resolveLink` (it
leaves exactly those two to it). It removes `<base>`, `<link>`, `<meta>`,
`<script>`, a `<style>` whose CSS can load, SVG animations that set `href`
or `src`, and the `srcdoc` and `ping` attributes; it resolves `href`
(a link on `<a>` and `<area>`, a load elsewhere), `action`, `formaction`,
`src`, `poster`, `data`, `background` and the other loading attributes,
filters `srcset` candidate by candidate, and drops a `style` or a
presentation attribute that can load (`url()` to anything but `#id`,
`image-set()`, `@import`, a CSS escape...).

Mermaid needs special care: it renders in the live page (it measures
text), in a temporary element of the body, so an `<img>` in a label or an
image node would load before any DOM guard. `export.js` wraps
`mermaid.render` as mermaid publishes itself (`globalThis.mermaid = ...`
goes through a setter) and holds a `<base href="about:blank">` while it
runs: every relative URL is then unresolvable and nothing loads. The
diagram lands in the inert document and `finalize` guards it, every
attribute included (a `click` to an exported page is rewritten, to
anything else dropped). Mermaid's own `new Image()` for a node goes through
the guard too, against the page's real URL.

Tests: `tests/unit/test_export_*.py` (the walk, the JSON and text goldens,
the writer), `tests/js/export.test.js` (the resolver),
`tests/e2e/test_markdown_export.py` (parity with the Files page, a page
tampered after export with every kind of reference, no request outside the
site, links, anchors, mermaid, theme, `file://`).

## A Files page "Export" button, later

The library is ready for it: a route calls `build_plan` and `write_site`
(no printing inside), and the exported pages need no new renderer. What a
button adds is the UI: the plan shown before writing (`Plan.to_json()`),
and where the folder goes.
