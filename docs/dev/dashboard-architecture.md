# Dashboard Architecture & UI Conventions

Reference for maintaining and extending the Merlin monitoring dashboard.

## Stack

| Layer | Tech | Notes |
|-------|------|-------|
| Backend | FastAPI | Async, one event loop for the pages, the scheduler and the watcher |
| Templates | Jinja2 | Server-side rendered, extends `base.html` |
| Syntax highlighting | highlight.js 11 | CDN, `github-dark-dimmed` theme |
| Auth | Cookie-based (HMAC-signed) | See [`auth-and-tunnel.md`](auth-and-tunnel.md) |
| Data | JSONL flat file | `logs/events.jsonl`, append-only |

## File Layout

```
merlin/
├── main.py                    # Entry point: FastAPI app, auth, module registration
├── auth.py                    # Cookie-based auth (HMAC-signed session cookies)
├── templates/
│   ├── base.html              # Shared layout: dynamic sidebar, nav, CDN scripts
│   └── login.html             # Password login page
├── static/
│   ├── theme.css              # The colour tokens (`:root`), linked before dashboard.css
│   ├── dashboard.css          # Dark theme, responsive
│   ├── dashboard.js           # Shared JS: API, auto-refresh, formatting
│   ├── favicon.svg            # The hat, served recolored by /static/favicon.svg
│   └── icons/<color>/         # The committed app icons per environment color
├── env_color.py               # The environment color: palette, setting, favicon, icon recipe
├── files/                     # File browser module
├── terminal/                  # Web terminal module
├── commits/                   # Commit browser module
├── job/                       # Jobs page and API
├── board/                     # The Sessions board of the terminal
├── notifications/             # The attention watcher, the event feed, Web Push
├── notes/                     # Notes editor module (built-in extension, off by default)
├── timeline/                  # Built-in activity-history extension (behind MERLIN_FEATURES=timeline)
└── lib/structured_log.py      # JSONL event writer (thread-safe, used by all emitters)
```

## Architecture Decisions

### Server-side rendered pages, client-side data

Pages are Jinja2 templates served by FastAPI. Data is fetched client-side via JSON API endpoints. This gives us:
- Fast initial page load (HTML is lightweight, no SPA framework)
- Dynamic data refresh without full page reload
- Easy to add new pages (just a template + route)

### Single JSONL event file

Lifecycle events go to one file (`logs/events.jsonl`). Each line is a JSON object with a `type` field (`job_dispatch` started/completed/failed, `job_runner_crash`, `webhook_request`, `attention_routed`, `push_failed`, `push_removed`, `app_started`, `app_stopped`); the jobs page reads the crashes and the webhook requests from it through `lib/event_log.py`. See [`logging-system.md`](logging-system.md).

### Live data

The Jobs page polls its own API; the terminal's Sessions board and the notifications ride `/api/board?since=` (a cursor, see [`notifications.md`](notifications.md)).

### Dashboard is the entry point

`main.py` starts uvicorn + the job scheduler + the attention watcher in a single process. Port 3123 by default.

Start command: `uv run main.py` (or `merlin restart` / `uv run cli.py restart` to restart in the background).

## CSS Conventions

### Theme

Dark theme using CSS custom properties in `:root`, defined once in `static/theme.css`. Every page links it just before `dashboard.css` (`templates/base.html`, so every page that extends it, `app/templates/player.html`, and the login page), and `merlin export md` copies it into an exported site:

```css
--bg-primary: #0f1117      /* page background */
--bg-secondary: #1a1d27    /* sidebar, detail sections */
--bg-card: #222633          /* cards */
--bg-hover: #2a2e3d         /* row hover */
--border: #2e3347           /* borders, grid lines */
--text-primary: #e4e6ed     /* headings, main text */
--text-secondary: #8b8fa3   /* body text, labels */
--text-muted: #5c6078       /* timestamps, less important */
--accent-blue: #4a9eff      /* links, active states */
--accent-green: #4ade80     /* success, online, and the favicon's default accent */
--accent-red: #f87171       /* errors */
--accent-orange: #fb923c    /* job badge */
--accent-yellow: #fbbf24    /* warnings */
--accent-purple: #a78bfa    /* agent badge */
```

Always use these variables — never hardcode colors.

### Responsive Breakpoint

Single breakpoint at `768px`:
- Above: sidebar visible (220px), main content offset
- Below: sidebar hidden, hamburger button shows, overlay on tap

### Component Classes

| Class | Usage |
|-------|-------|
| `.card` | Container with bg-card, border, border-radius |
| `.feed-badge` | Colored label (`.badge-success`, `.badge-error`) |
| `.log-table` | Full-width table for logs |
| `.row-detail` | Hidden expandable row (toggle `.open` to show) |
| `.detail-section` | Styled block inside expandable row (blue left border) |
| `.tabs` / `.tab` | Tab bar with `.active` state |
| `.filters` | Flexbox row for filter controls |
| `.empty-state` | Centered icon + message when no data |

## Design System

### Principles

- **Dark-first** — All components designed for the dark theme. Never hardcode colors; always use CSS variables.
- **Bordered containers** — Interactive elements (buttons, cards, inputs) have `bg-card` background + `border`. This makes them feel grounded and clickable.
- **Subtle until hovered** — Default state is muted (`text-secondary` or `text-muted`). Hover brightens to `text-primary` or shifts to accent color.
- **No build step** — All assets are plain CSS/JS or CDN. No preprocessors, bundlers, or frameworks.
- **Single breakpoint** — `768px` separates desktop from mobile. One breakpoint keeps responsive logic simple.

### Icons

Source: [Lucide](https://lucide.dev/) (MIT license, successor to Feather Icons).

Convention: inline `<svg>` elements — no icon font, no sprite sheet, no library to load.

```html
<svg width="18" height="18" viewBox="0 0 24 24" fill="none"
     stroke="currentColor" stroke-width="2"
     stroke-linecap="round" stroke-linejoin="round">
  <path d="..."/>
</svg>
```

Standard size is `18x18` inside a `34x34` button. Icons inherit color from the parent via `stroke="currentColor"`.

### Buttons

**Icon buttons** (`.btn-icon`) — compact square buttons for toolbars:

| Modifier | Idle | Hover | Use case |
|----------|------|-------|----------|
| *(none)* | `bg-card`, `text-secondary` | `bg-hover`, `text-primary` | Default actions (edit, cancel) |
| `.btn-icon-primary` | `accent-blue`, white | Darker blue | Primary action (save) |
| `.btn-icon-danger` | `bg-card`, `text-secondary` | Red border + `accent-red` | Destructive action (delete) |

```css
.btn-icon {
    width: 34px; height: 34px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--bg-card);
}
```

**Text buttons** — used when icons aren't enough (e.g., vim mode toggle `.btn-vim`). Same `bg-card` + `border` base, monospace font for mode indicators.

**Trigger buttons** (`.palette-trigger`) — wider, with label text + keyboard hint. Used for search / command palette entry points.

### Spacing

| Token | Value | Usage |
|-------|-------|-------|
| Tight | `4px` | Between related icon buttons in a toolbar group |
| Normal | `8px` | Between unrelated toolbar items, form fields |
| Section | `16px` | Between content sections, toolbar-to-content |
| Card | `20px` | Padding inside cards, grid gaps |
| Page | `24px–28px` | Main content padding |

### Typography

Primary font: **Geist** by Vercel (loaded from Google Fonts in `base.html`).

| Context | Font | Size | Weight |
|---------|------|------|--------|
| Body text | Geist | 14–16px | 400 |
| Headings | Geist | 16–28px | 600–700 |
| Notes editor (CodeMirror) | Geist | 15px | 400 |
| Notes rendered view | Geist | 16px | 400 |
| Code blocks / logs | `'Geist Mono', monospace` | 11px | 400 |
| Badges / labels | Geist | 11–12px | 500–600 |
| Mode indicators (VIM) | `'Geist Mono', monospace` | 11px | 700 |

Geist is used for all UI text. Geist Mono (loaded from Google Fonts alongside Geist) is used for code blocks, log entries, terminals, and mode indicators.

The notes editor uses Geist at `15px` with `line-height: 1.75`, matching the rendered view for a seamless writing experience.

### Color Usage

| Color | Semantic meaning |
|-------|-----------------|
| `accent-blue` | Primary actions, links, active nav, save |
| `accent-green` | Success, online status, vim mode active |
| `accent-red` | Errors, destructive actions (delete hover) |
| `accent-yellow` | Warnings (push failed) |
| `accent-orange` | Job-related badges |
| `accent-purple` | Agent badges |

For tinted backgrounds (active states, hover), use the accent color at 8–15% opacity:
```css
background: rgba(52, 211, 153, 0.08);   /* green tint */
border-color: rgba(52, 211, 153, 0.3);  /* green border */
```

### Toast Notifications

Toasts appear bottom-right, auto-dismiss after 4 seconds. Three variants:

| Type | Background | Border | Text color |
|------|-----------|--------|------------|
| `.toast-success` | Green 15% | Green 30% | `accent-green` |
| `.toast-warning` | Yellow 15% | Yellow 30% | `accent-yellow` |
| `.toast-error` | Red 15% | Red 30% | `accent-red` |

### Toolbar Pattern

Toolbars use flexbox with `justify-content: space-between`:
- **Left side**: navigation/search (palette trigger)
- **Right side**: action buttons (edit, save, cancel, delete)

On mobile, the right side wraps with `flex-wrap: wrap` and `justify-content: flex-end`.

Buttons that only appear in certain modes (edit vs view) are toggled via inline `style.display` from JS, not CSS classes.

## JS Conventions

### Modules in `dashboard.js`

- **`API.get(url)`** — fetch wrapper, auto-handles 401 (reloads page for re-auth)
- **Time formatting** — `formatDateTime`, `timeUntil`, `timeAgo`, `formatDuration`, `utcString` — all render in browser local timezone, UTC on hover via `title` attribute

### Per-page JS

Each template has a `{% block scripts %}` with page-specific logic. Pattern:

```javascript
document.addEventListener('DOMContentLoaded', () => {
    loadData();                       // initial fetch
    setInterval(loadData, 5000);      // poll every 5s
});
```


## API Endpoints

### Core (main.py + job/routes.py)

| Endpoint | Returns |
|----------|---------|
| `GET /api/jobs/jobs` | The jobs with their state and next run |
| `GET /api/jobs/jobs/{id}/logs` | A job's run history, one entry per run |
| `GET /api/jobs/crashes` | Recent `job_runner_crash` events (the banner) |
| `GET /api/board?since=` | The windows and the notification events since a cursor |
| `GET /api/settings` | The settings state (booleans and masked values) |

### Notes

| Endpoint | Returns |
|----------|---------|
| `GET /api/notes` | List all notes: `[{path, title, summary, tags, mtime}]` |
| `GET /api/notes/{path}` | Raw markdown content of a note |
| `PUT /api/notes/{path}` | Save note, git commit+push |
| `POST /api/notes/upload` | Upload media file to `notes/media/` |

### Commits

| Endpoint | Returns |
|----------|---------|
| `GET /api/commits?skip=&limit=&search=&since=&until=` | Paginated commit list with stats |
| `GET /api/commits/{hash}` | Single commit metadata + file list |
| `GET /api/commits/{hash}/diff` | Parsed unified diff (hunks + lines) |
| `GET /api/commits/{hash}/file/{path}` | Full file content with gutter annotations |
| `GET /api/commits/compare?base=&head=[&mergebase=1]` or `?worktree=1` | A `base..head` comparison: kind, resolved refs, included commits, files with stats (see [`commit-review.md`](commit-review.md)) |
| `GET /api/commits/compare/diff` | Parsed unified diff of a comparison |
| `GET /api/commits/compare/file/{path}` | Full file at the head of a comparison, with gutters |
| `GET /api/commits/refs` | Local and remote branches, the current branch, the guessed default base |
| `GET`, `POST /api/commits/reviews`, `GET`, `PATCH /api/commits/reviews/{id}`, `GET .../diff`, `.../file/{path}`, `PUT .../viewed/{path}`, `POST .../comments[/{cid}/replies\|resolve\|reopen]` | Saved reviews with viewed files and comment threads, one JSON file each under `~/.merlin/reviews/` (see [`commit-review.md`](commit-review.md)) |

### Files

| Endpoint | Returns |
|----------|---------|
| `GET /api/files/browse?path=` | Directory listing OR file info (auto-detects) |
| `GET /api/files/content?path=` | Text file content (up to 2 MB, with truncation flag) |
| `GET /api/files/raw?path=` | Raw file (FileResponse for images/downloads) |
| `GET /api/files/view-url?path=` | Mints a sandboxed preview URL for an `.html`/`.htm` file |
| `GET /files-view/{token}/{path}` | **Public, token-gated.** Serves the previewed page and its assets (see below) |

#### Sandboxed HTML preview (`files/html_view.py`)

HTML files run as pages in the viewer, so their scripts must never get the
dashboard's privileges: same-origin with the dashboard, a previewed script
could drive `/api/terminal`, a shell. The page therefore runs in an **opaque
origin**: the viewer's iframe is `sandbox`-ed without `allow-same-origin`,
and every `/files-view` response carries `Content-Security-Policy: sandbox
...` with the same flags, so the open-in-new-tab case is sandboxed too.

An opaque-origin page sends no session cookie on its subresource requests,
so `/files-view` cannot sit behind `require_auth`. It is mounted by the
files module's `register_routes` escape hatch, outside `/api` (the
`/webhooks` precedent), and authenticates by a **capability token** in the
first path segment: `<b64url(root)>.<expiry>.<hmac>`, signed with a
per-process random secret (a restart invalidates every link), valid 12 h,
granting read access under one root, the HTML file's folder. Relative URLs
in the page resolve under the same token. Scope rules: any hidden path
segment is a 404, the resolved path (after symlinks) must stay inside the
root, `validate_path`'s blocklist applies, directories are never listed.

Other response headers: `Access-Control-Allow-Origin: *` (the page's
origin is `null`, and module scripts and `fetch()` are CORS requests; the
token is the gate), `Referrer-Policy: no-referrer` (the token must not leak
to CDNs), `nosniff`, `no-store`. HTML documents get a small shim injected
first in `<head>` that swaps the `localStorage`, `sessionStorage` and
`document.cookie` the opaque origin refuses for in-memory versions, so apps
run instead of throwing.

Accepted residual risk (a product decision): a hostile page can read the
non-hidden files under its folder and send them out, since outbound network
stays open for CDNs. Rejected alternatives: unsandboxed same-origin (a
shell from previewing a file), and a second server on another port (does
not reach through Merlin Cloud or a tunnel, and cookies ignore ports).
Design history: `epics/cli/html-preview/` in merlin-saas.

## Modules

All modules follow the same self-contained structure:

```
module/
├── __init__.py       # Exports api_router / page_router (+ optional URL_SLUG, STATIC_DIR)
├── routes.py         # api_router (API) + page_router (pages), no hardcoded prefixes
├── templates/        # Jinja2 templates extending base.html
└── static/           # Module-specific CSS + JS
```

Registration in `main.py` — the framework owns namespacing and auth via one
helper (`mount_module`), used for both core modules and extensions:
```python
import module

mount_module(module, "module")
# api_router  → /api/{slug}  (authed)
# page_router → /{slug}      (authed)
# STATIC_DIR  → /static/{id}
# register_routes(app) → escape hatch for anything the two routers can't express
# slug = URL_SLUG or the module id
```

Routes declare paths **relative** to the slug (`@page_router.get("")` → `/{slug}`,
`@api_router.get("/x")` → `/api/{slug}/x`). Static mounts happen inside
`mount_module`, **before** the general `/static` mount, for route priority. See
[`extension-system.md`](extension-system.md) for the full contract.

### Notes Editor

```
notes/
├── __init__.py            # Exports api_router, page_router, STATIC_DIR
├── routes.py              # Pages (/notes, /notes/{path}) + API endpoints
├── git_ops.py             # Async git add/commit/push
├── frontmatter.py         # YAML frontmatter parser
├── templates/
│   ├── notes_index.html   # Index: recent notes, tag cloud, command palette
│   └── notes_view.html    # View + edit mode (JS toggles between them)
└── static/
    ├── notes.css          # Notes-specific dark theme styles
    └── notes.js           # Palette (fuse.js), viewer (marked.js), editor, upload
```

**Pages:** `/notes` (index), `/notes/{path}` (view/edit), `/notes/tags/{tag}` (tag filter)

**CDN deps:** fuse.js (fuzzy search), marked.js (markdown rendering), highlight.js (code blocks).

### Agent Activity Timeline

```
timeline/
├── __init__.py            # Built-in extension interface and startup hook
├── routes.py              # /timeline page, consent, bounded live API
├── schema.py              # Typed provider-neutral v1 records
├── writer.py, store.py    # Locked JSONL append, cursor reads, span context
├── providers.py           # Claude Code and Codex payload normalization
├── model.py               # Pure points/spans/tracks assembly
├── commands/emit.py       # merlin timeline emit
├── templates/timeline.html
└── static/timeline.css, timeline.js
```

The Timeline is an enabled-by-default built-in extension, not a core page. It
polls an opaque cursor about every 1.5 seconds, advances open spans locally, and
buffers updates while Frozen. The DOM renderer caps retained items, packs
overlaps into stable sub-lanes, and preserves selection and URL state across
polls. Range controls accept five minutes through seven days and Fit derives its
scale from the actual viewport. Provider capture records lifecycle boundaries,
not individual tool calls; meaningful automation remains an explicit emitter
event. See [`agent-activity-timeline.md`](agent-activity-timeline.md) for its
storage, consent, API, and privacy contracts.

### Commit Browser

```
commits/
├── __init__.py            # Exports api_router, page_router, STATIC_DIR
├── routes.py              # Pages + API endpoints
├── git_parser.py          # Git log/diff parsing helpers (subprocess calls to git)
├── compare.py             # base..head comparisons: ref safety, single commit, range, branch, working tree
├── reviews.py             # Saved reviews store: one JSON per review under ~/.merlin/reviews/, flock + atomic write, viewed hash, comments + re-anchoring
├── review_cli.py          # merlin review: the agent's CLI over the same store (list/show/diff/comment/reply/resolve)
├── templates/
│   └── commits.html       # SPA: 3 views (list, diff, file) + the compare sheet
└── static/
    ├── commits.css        # Diff colors, sticky file header, select mode, compare sheet, mobile
    ├── compare-model.js   # Pure model: selection reducer, comparison titles (node-tested)
    └── commits.js         # IIFE: routing by target, diff rendering, highlight.js, gutter nav
```

**Pages:** `/commits` (list), `/commits/{hash}` (diff), `/commits/{hash}/file/{path}` (full file), `/commits/compare?base=&head=` and `/commits/compare/file/{path}` (a comparison), `/commits/reviews/{id}` and `/commits/reviews/{id}/file/{path}` (a saved review), see [`commit-review.md`](commit-review.md)

**SPA pattern:** Single template with 3 views toggled via `display: none`. Uses `history.pushState` + `popstate` for browser navigation. `routeFromUrl()` on load for deep linking.

**Syntax highlighting:** Collects all `<code>` elements, joins text, runs `hljs.highlight()` as a single block, then splits result by newlines and redistributes to individual elements. This preserves correct multi-line highlighting (string continuations, block comments).

**Gutter navigation:** File view has colored gutter bars (green=added, blue=modified, red=deleted) with a floating action button (FAB) for prev/next change navigation. Diff mode toggle shows deleted lines inline.

**CDN deps:** highlight.js (`github-dark-dimmed` theme).

### File Browser

```
files/
├── __init__.py            # Exports api_router, page_router, STATIC_DIR
├── routes.py              # Pages + API endpoints
├── fs_helpers.py          # Path validation, directory listing, file reading, type detection
├── templates/
│   └── files.html         # SPA: 2 views (directory listing, file viewer)
└── static/
    ├── files.css          # Directory entries, breadcrumbs, image preview, binary info, mobile
    ├── files.js           # IIFE: routing, browse, text/image/binary rendering, the markdown host
    ├── markdown-render.js # Shared markdown renderer (window.MerlinMarkdown), also used by exported pages
    └── markdown-render.css # .markdown-body and mermaid rules, mobile included
```

**Markdown:** one renderer for the Files page and the pages `merlin export md` writes. `MerlinMarkdown.render(markdown, host)` holds the marked configuration (GFM, heading ids), parses in an inert document, resolves every image and link through the host, renders mermaid fences and `.mmd` images (mermaid lazy-loaded, dark theme), highlights code with hljs, wires in-page anchors, and returns the `.markdown-body` element. The Files host (`filesMarkdownHost` in `files.js`) points images at `/api/files/raw`, links at the file browser with `data-internal` and SPA navigation, and reads `.mmd` images through `/api/files/content`. `files.css` holds no `.markdown-body` rule: they all live in `markdown-render.css`. The export host, its manifest guard and the exported pages: [`markdown-export.md`](markdown-export.md).

**Pages:** `/files` (root `/`), `/files/{path}` (deep link to any filesystem path)

**SPA pattern:** Single template with 2 views (directory listing + file viewer). The `/api/files/browse` endpoint returns `{type: "directory", ...}` or `{type: "file", ...}` — JS decides which view to show based on the response.

**API uses query params** (`?path=/some/file`) instead of path params to avoid URL encoding issues with slashes and dots in filenames.

**Security:** All paths resolved via `validate_path()` which resolves symlinks/`..`, then blocks `/proc/`, `/sys/`, `/dev/`. Read-only (no write endpoints).

**File type detection:** Multi-strategy — file extension, known filenames (e.g. `Makefile`), MIME type, and binary sniffing (null byte detection) for extensionless files.

**Text files:** Rendered with line numbers + highlight.js syntax highlighting. 2 MB size limit with truncation notice + download link. Wrap toggle for long lines.

**Images:** Inline preview via `/api/files/raw`, with size + MIME info.

**Binary files:** Info card with file icon, name, size, extension, and download button.

**CDN deps:** highlight.js (`github-dark-dimmed` theme).

### Web Terminal

```
terminal/
├── __init__.py            # Exports api_router, page_router, register_routes
├── routes.py              # Page + API; /ws/terminal2 WebSocket via register_routes (escape hatch)
├── native.py, control.py  # The tmux control-mode bridge and its client
├── static/native/         # The page's scripts: decoder, renderer, engine, input, toolbar, page
└── templates/
    └── terminal-native.html   # The terminal page, its toolbar, the shared chrome partials
```

**Pages:** `/terminal` (`/terminal/native`, its old address, redirects there with the query)

**WebSocket:** `/ws/terminal2` — a tmux control-mode client per page; tmux's grid mirrored as real DOM text. Auth via session cookie on the WebSocket upgrade request (browsers send cookies automatically). Needs tmux 3.8, which Merlin requires at launch.

**Features:** native scrolling, selection and keyboard on a phone, tmux session persistence (`merlin-dev`), mobile key toolbar, voice input via Whisper transcription.

**Vendored deps:** xterm.js (its parser only, never opened) and its Unicode 11 addon, for the decoder.

**Note:** Terminal handles its own auth internally (WebSocket cookie check) rather than using `Depends(require_auth)` on the router.

### Jobs Dashboard

```
job/
├── routes.py             # /jobs page + REST API
├── tz.py                 # job_timezone_default() — shared UTC-fallback tz resolver
└── templates/jobs.html   # Jobs/Logs tabs + create/edit modal
```

**Pages:** `/jobs` (see [`job-system.md`](job-system.md) for the backend).

**Create/edit modal** — two coordinated pieces, both vanilla JS on the `Jobs` object:

- **Schedule builder.** A "Repeat" `<select>` (Every N minutes / Hourly / Daily /
  Weekly / Monthly / Custom) reveals only the contextual fields for the choice
  (minutes number, hourly minute, `<input type="time">`, weekday chips + time,
  day-of-month + time, or a raw cron field for Custom). Weekday chips map M–S to cron
  DOW `1,2,3,4,5,6,0` with Weekdays/Weekends/Every-day quick buttons. `builderToCron()`
  writes the generated cron into a hidden `#field-schedule`; `cronToBuilder(expr)`
  round-trips a stored expression back into the builder for edit mode, falling back to
  Custom for shapes it doesn't recognize. We stay 100% on cron — storage and the
  scheduler are untouched; this is presentation only. On every change it debounces a
  call to `POST /api/jobs/validate-schedule` and renders the plain-English description
  (via the `cron-descriptor` dependency), the timezone, the next 3 runs, and the raw
  `cron:` line. The preview is **timezone-correct**: runs are computed and preformatted
  in the job's scheduling timezone, so it matches when the job fires.
- **Per-job timezone.** A timezone `<select>` (`#field-timezone`, populated from
  `Intl.supportedValuesOf('timeZone')`) defaults to the browser's zone
  (`Intl.DateTimeFormat().resolvedOptions().timeZone`) for new jobs, or the stored zone
  when editing. It is sent to the preview endpoint and saved as the job's `timezone`, so
  schedules are DST-aware (17:00 stays 17:00 across the time change). Jobs without a
  timezone fall back to the server-wide `JOB_TIMEZONE`. Cards show the zone when set.
- **Action toggle.** A segmented control (`.segmented`, `#field-type`) switches between
  **Agent prompt** (textarea + agent-only options grouped under an "Advanced"
  disclosure: Max turns, Session mode) and **Shell command** (command textarea +
  optional working-dir whose placeholder is the resolved `default_working_dir`). The
  advanced disclosure is hidden entirely for command jobs. **Save & run now** saves,
  triggers `POST /api/jobs/jobs/{id}/run`, and deep-links to the Logs tab via a
  `#logs=<id>` hash handler. Job cards show a type badge (`🤖 agent` purple /
  `>_ command` green-mono), command jobs render the command preview.

**Dependency:** `cron-descriptor` (in `pyproject.toml`) powers `cron_to_human()`.

### Session Switcher

```
board/
├── __init__.py            # Exports api_router, STATIC_DIR, URL_SLUG
├── sweep.py               # tmux sweeps (list-sessions + list-windows -a) and the
│                          #   command layer (switch-client, create/rename/kill)
├── model.py               # build_tree() — sessions -> windows, pure
├── routes.py              # /api/board (GET tree; POST session/window mutations)
└── static/board.css, board.js
```

The switcher is a **faithful view of tmux's session -> window tree** plus an
agent-activity overlay. It uses tmux's own words: **sessions** (organised by the
user, often one per project) each holding **windows** (tabs). Every session and
every window is shown, agent-running or not; a window carrying `@agent_state`
gets an activity dot (○ idle / ◐ busy / ? ask / ● done), a plain window a faint marker.
This is the deliberate reversal of the old agents-only board (see the archived
`sessions-board` epic, superseded by `session-switcher`).

**Surface:** there is no page of its own. It renders **inside the web terminal**
(`terminal/templates/terminal-panels.html`, wired by `terminal-chrome.html`) — a
**fullscreen modal on mobile, a resizable docked panel on desktop** (terminal +
panel are flex siblings under `.main`; a `#sessions-divider` drags the boundary,
persisted in `localStorage`; the terminal refits itself). A "Sessions" button
sits far-right of the terminal status bar; its badge shows the waiting count
**aggregated across all sessions**. `board.js` mounts via
`window.SessionsBoard.init({container, onAttention, onJump, onClose})`. The
terminal draws no window tabs: the panel lists the windows, and `switch-client`
on the page's own connection follows the current session.

**Switching is per-client, over the WebSocket — not HTTP.** Only the terminal
socket knows which tmux client this browser is (it derives the client tty with
`os.ptsname()` on the PTY master `pty.fork()` returned, which *is* the pts given
to the tmux client). Tapping a session
sends `{type:"switch", target:"<session>"}`; tapping a window sends
`target:"<session>:<window_id>"` (switch + select in one call). The server runs
`tmux switch-client -c <tty> -t <target>` so one browser tab never moves another,
then replies with a NUL-prefixed `{type:"session"}` control frame naming the
client's current session. The terminal JS intercepts that frame (never writes it
to the screen) and calls `SessionsBoard.setCurrentSession()`. The board polls
`GET /api/board?current=<name>` so the tree can mark the current session.
`window.MerlinTerminal.switchSession(target)` is the bridge board.js calls.

**Data flow.** The switcher never owns the live signal — tmux does. `GET
/api/board` runs `tmux list-sessions -F` + `tmux list-windows -a -F` (`sweep.py`)
and returns `model.build_tree(...)`: sessions in tmux order, each grouping its
windows by tmux index, with per-session counts and a global attention total. No
durable store — names come from tmux (`rename-session` / `rename-window`), order
is tmux's own. The `@agent_state` overlay, the stable `@agent_sid`, the pinned
launch cwd `@agent_cwd`, and family links `@agent_parent` / `@agent_relation` are
still stamped by the tmux hooks (`terminal/hooks/`), used here for the activity
dot, project label, and child nesting.

**Mutations.** Session/window edits are **global** tmux ops (any client): `POST
/api/board/session/new` (create-or-switch by directory — reuses an existing
session with that basename), `/session/rename`, `/session/kill` (refuses the last
session), `/window/rename`, `/window/kill`. Switching and jump-to-window are
**per-client** and live on the terminal WebSocket, as above.

**Design invariants** (from the `session-switcher` epic):

- **Honest tmux mapping.** Sessions and windows are real tmux objects; the counts
  match what a tmux user sees. Names/order are tmux's, not a separate store.
- **Show the whole tree.** All windows appear (not only agent windows); the agent
  state is an annotation, not the gate for showing a window.
- **Stable position.** Sessions and windows keep tmux's order (session name,
  window index); nothing reorders by state. Current session/window is marked in
  place, per-client.
- **Families.** `child` nests one indent under its parent within a session;
  `sibling` (the default) stays flat. Depth-capped in CSS.

**Notifications.** The poll also carries attention events (`?since=<cursor>` →
`events`, `cursor`, `dropped`): a window flipping to done or ask becomes a
browser notification, an app badge, a title count and a Web Push. See
[`notifications.md`](notifications.md).

**Known limits:** in-session Task sub-agents (no tmux window) do not surface
separately. SSH clients attach to `merlin-dev` and use the tmux status line to
switch windows; the web switcher is a browser feature.

## Browser Page Titles

Titles are navigation metadata for people running several Merlin instances and
many tabs. The shared grammar puts the specific part first and the environment
last, the order the notifications use (`window · session · environment`):

```text
<compact context> · <lowercase app> · <machine>
```

`handoff · merl · term · merlin`, `README.md · files · merlin`, `term · merlin`
before any context. Browsers truncate the right side of a narrow tab, so what
survives is the thing the tab shows, which is what one has in mind; the
environment is the part read least often, and the environment color (below)
tells instances apart at a glance. This supersedes the machine-first order of
`epics/cli/archive/browser-tab-titles/` (2026-09-20).

`lib/merlin_ext.py` publishes `machine_name` to every template. Managed
instances use `MERLIN_ENVIRONMENT_SLUG`. An instance connected to the portal
without that variable (the founder's sandbox) uses the slug the portal's
whoami returns, memoized with the public host in `job/webhook.py`. Self-hosted
instances use the OS hostname. The same name goes into the web app manifest and
the notification titles. `templates/base.html` owns the machine suffix and each
page's `title` block supplies its lowercase app label, preceded by any
server-rendered context (`#tag · notes`). Do not add `Merlin` or `Dashboard`;
the favicon carries product identity. The generic no-metadata fallback remains
`Merlin`.

Client-rendered context uses `static/page-title.js` rather than writing
`document.title` directly. Keep it compact: Files uses the current path leaf,
Commits the repository leaf, Notes the note title, and Terminal the confirmed
tmux `window · session`. Missing context is omitted without leaving a separator.

## Environment Color

One palette color per instance, so the favicon, the installed app's icon, the push icon
and the sidebar's brand mark tell `merlin` from `arts` before any word is read. The
module is `env_color.py` at the root, beside `paths.py`. The epic is
`epics/cli/environment-color/` in merlin-saas.

**The palette.** Eight named colors, the current green first as the default: `green
#4ade80`, `blue #60a5fa`, `violet #a78bfa`, `pink #f472b6`, `red #f87171`, `orange
#fb923c`, `yellow #facc15`, `cyan #22d3ee`. Named, never a free value: the app icons are
rendered once at build time and committed, so an instance needs no rasterizer.
`normalize` lowercases and trims, and reads an unknown or empty value as `green`, never an
error.

**The setting.** `MERLIN_ENV_COLOR` in `config.env`, written by `POST /api/settings` (a
palette name in any case, an empty string or `null` to go back to the default, any other
string or JSON type answered with 422 and the saved value left alone) and read back by
`GET /api/settings` as `env_color`, with `env_palette`. `env_color.current()` is the one
resolver: `config.env` first (the last occurrence of the key, as `_read_config_env`
reads it), then the process environment (a container started with the variable), then the
default. It is read at request time, so a save shows on the next page load, the next
manifest fetch and the next push with no restart. The write keeps the process
environment in step, because `config.env` is loaded into it at boot with setdefault
semantics and it is the read fallback. `_write_config_env` replaces the file atomically
(a sibling temp file, mode 0600, `os.replace`), so a reader during a save never sees a
truncated file.

**Settings.** The "Environment" section shows the environment name (`machine_name`,
read-only) and the "Environment color" row: eight `role="radio"` buttons, each carrying
its hex as `--swatch` inline from the Python palette, the current one rendered selected
server-side. A click saves through `static/env-color-save.js`, a pure controller with
node tests (`tests/js/env-color-save.test.js`): one save in flight, the latest click
queued behind it, a response applied only when no newer choice waits, and on a failure
the confirmed color put back on the swatch, the mark and the favicon link with a red
message. A success updates the favicon link and the mark in place.

**What the color paints, and only that.** The favicon's mark and border, the app icons'
mark, the push icon, the sidebar's brand mark. The plate stays `#1e2035`, the manifest's
`theme_color` and `background_color` stay the page background, no design system variable
changes and no control is restyled. The mark reads `var(--env-color, var(--accent-green))`
in `.sidebar-logo`, and `base.html` sets `--env-color` inline on that element from the
name it resolved once for the render (`{% set env_color_name = env_color() %}`, then
`env_accent(env_color_name)`), so the favicon link and the mark of one page never
disagree.

**The favicon is served.** `GET /static/favicon.svg` is a route declared before the
static mount, so it takes the path over the file on disk: the SVG with its accent
(`#4ade80`, on the mark's fill and the plate's stroke, nothing else) substituted. The page
links it as `/static/favicon.svg?c=<color>`: the query is a cache key the route ignores,
so a browser refetches after a change. The static middleware marks it `no-store` like the
rest of `/static/`. The file on disk keeps the default green, and so does
`favicon.ico`, the fallback for browsers without SVG favicon support (Safari before
26.0 among them), listed first with `sizes="32x32"` so the browsers that read SVG prefer
the SVG. A browser that falls back to the ICO shows the green hat in its tab strip. The
in-tab notification icon is the same URL, so it is colored too.

**The app icons are committed.** `uv run scripts.py render-icons` renders, with
`rsvg-convert`, four PNGs per color under `static/icons/<color>/`: `icon-192.png`,
`icon-512.png`, `icon-maskable-512.png` (512) and `apple-touch-icon.png` (180). One
recipe, `env_color.app_icon_svg`: a full-bleed dark plate with no border and the favicon's
mark (read from `favicon.svg`, so the icons cannot drift from it) centered at 56 percent
of the plate, inside the inner 80 percent that iOS's squircle and Android's maskable masks
leave whole. Only the favicon keeps its border: a tab applies no mask, and at 16 pixels
the border is what reads as a plate. Run the command after a change to the palette or
the favicon and commit the PNGs. `tests/unit/test_env_color.py` asserts that every palette
color has its four files at their sizes (a color cannot be added without its icons), that
the plate reaches every edge and the accent sits on the center line (pixels read by a
small PNG decoder in the test), and, where `rsvg-convert` is installed, that the committed
bytes equal a fresh render of the recipe.

**The manifest and the push.** `build_manifest(machine, color)` points the three icons at
the chosen set, and `/manifest.webmanifest` reads the color at request time. `base.html`
links the manifest as `/manifest.webmanifest?c=<color>` and the touch icon at
`/static/icons/<color>/apple-touch-icon.png`. iOS reads the manifest at install, so an
installed app keeps its icon until it is reinstalled (the user doc says so). The push
payload carries `icon`, the color's `icon-192.png`, and the worker falls back to the green
one (see [`notifications.md`](notifications.md)).

**Tests.** `tests/unit/test_env_color.py` (the palette, the setting, the route per color,
the API, the page shell, the icons, the manifest, the push icon),
`tests/js/env-color-save.test.js` (the save queue), `tests/e2e/test_environment_color.py`
(a throwaway with `MERLIN_ENV_COLOR=blue`: the links, the served favicon, the manifest and
its icons, the Settings row, a click saved and reflected on the next load).

## Adding a New Page

1. Create `templates/newpage.html` extending `base.html`
2. Add the route to the module's `page_router` (relative path, e.g. `@page_router.get("/newpage")` → `/{slug}/newpage`); app-shell pages go in `main.py`
3. For extensions: export `NAV_ITEMS` from the extension module. For core pages: add to `CORE_NAV_ITEMS` in `main.py`
4. Poll the page's own API for live data (the Jobs page is the model)
5. Validate with screenshots: `uv run .claude/skills/screenshot/screenshot.py --all http://localhost:3123 --user admin --pass <pass>`

## Structured Log Format

### Writing events

```python
from structured_log import log_event

log_event("job_runner_crash", exit_code=1, stderr="...")
log_event(
    "webhook_request",
    source="job",
    target="daily-digest",
    outcome="fired",
    ip="...",
    run_id="...",
)
```

### Reading events

`lib/event_log.py` has `read_events(event_type=None, since=None, until=None)` which parses the JSONL into typed models with optional filtering.

## Visual Validation

Always validate UI changes with screenshots before marking done:

```bash
uv run .claude/skills/screenshot/screenshot.py --all http://localhost:3123 --user admin --pass <pass>
```

This captures 18 screenshots (3 pages x 6 viewports). Read the PNGs to verify layout, responsiveness, and rendering.

## Apps (flagged)

Behind `MERLIN_FEATURES=app`; full reference in
[`app-streaming.md`](app-streaming.md).

- **Terminal**: the terminal page renders `#app-btn`, `#app-divider` and
  `#app-panel` and includes `app/static/terminal-panel.*` and `client.js` only
  when `app_enabled` (flag on and the extension loaded). The page dispatches a
  generic `merlin:terminal-window` event (`session`, `windowId`, `window`)
  whenever its tmux window changes. On desktop the app panel takes the
  Sessions panel's docked slot (`.main.app-open` plus `panel-collapsed`) and
  gives it back on close; opening Sessions closes it. On mobile it is a
  floating mini-player placed above `#terminal-toolbar` and the status bar.
- **Player** (`/apps/{id}/play`) is a standalone page, not `base.html`: black
  stage, ⋯ sheet, status chip, touch controls, `(pointer: fine)` hides the
  touch-only parts.
- **Apps page** (`/apps`) extends `base.html`: cards, a modal form that
  becomes a bottom sheet under 768px, and the shared folder picker.
