# Export

`merlin export md` turns markdown documents into a static site rendered
exactly like the [Files](files.md) page: the same fonts, colours, code
highlighting and Mermaid diagrams, with the document's images and, when
you ask, every document it links. The result is a plain folder you can
serve from any static file server (Caddy `file_server`, nginx, `python -m
http.server`) or open from disk. Merlin writes the folder; putting it
online is up to you.

```bash
merlin export md docs/guide.md --plan               # what would go, writes nothing
merlin export md docs/guide.md --follow --plan      # with every linked document
merlin export md docs/guide.md --follow --out /tmp/guide-site
```

## The command

```
merlin export md DOC.md [OTHER.md...] [--follow] [--exclude PATH]... [--include PATH]...
                 [--out DIR] [--plan] [--json]
```

- **Documents**: one or more `.md` or `.markdown` files. The first is the
  **entry**: the site's `index.html` opens it. Paths resolve against the
  current directory.
- **`--follow`**: follow links to other markdown documents, transitively,
  with no depth limit. Without it, only the documents you name are pages,
  and a link to another document is cut ("not followed").
- **`--exclude PATH`** (repeatable): leave out a file, or everything under
  a directory, and whatever is only reachable through it.
- **`--include PATH`** (repeatable): add a file that would be cut, whatever
  the reason (outside the repository, ignored by git, not markdown, not
  followed). It need not be linked from anywhere. A file only, not a
  directory.
- **`--plan`**: print what would be exported and write nothing.
- **`--json`**: print the plan as JSON (below), with or without `--plan`.
- **`--out DIR`**: write the site there. Required unless `--plan`. `DIR`
  must not exist or be an empty directory: the export never deletes or
  overwrites anything. Parents are created.

Exit codes: `0` success, `2` a usage error (a missing document, a
directory given as a document, a non-empty `--out`, the same path in
`--include` and `--exclude`...), `1` a failure while writing. A cut link is
never an error.

## What goes, and what is cut

Every image of every exported document goes (markdown images and
`<img src>` in raw HTML), `.mmd` files used as images included: they
render as diagrams. Links to `http(s)` and `mailto:` stay as they are.
Other linked files (PDF, CSV, code, HTML...) are listed in the plan and cut
unless you `--include` them.

**The boundary is the entry's git repository.** Changing repository often
means changing confidentiality (a public project linking a private one),
so the export never leaves it on its own:

- a link that resolves outside the repository is cut, and a submodule is
  another repository;
- files git ignores (`.env`, private folders) are cut; a tracked file is
  never treated as ignored;
- symlinks are followed to where they really point: a link inside the
  repository that points outside it is outside;
- absolute links (`/home/me/project/x.md`, `~/project/x.md`) resolve like
  relative ones and face the same boundary.

A document outside any repository (a scratch directory) has its own
directory and its subdirectories as the boundary. Documents named on the
command line and `--include` files go in whatever the boundary says; the
boundary stays the entry's for every link.

The cut reasons, as the plan prints them and as the JSON names them:

| Text | JSON `reason` | `--include` lifts it |
|---|---|---|
| outside the repository | `outside_repository` | yes |
| outside the directory | `outside_directory` | yes |
| ignored by git | `git_ignored` | yes |
| not a markdown file | `not_markdown` | yes |
| not followed | `not_followed` | `--follow` (or `--include`) |
| missing | `missing` | no |
| directory | `directory` | no |
| excluded | `excluded` | no |
| unsupported link | `unsupported_link` (`file:`, `javascript:`, `//host`...) | no |

A YAML frontmatter is removed from the exported page (the Files page shows
it as it is). The tab title is the frontmatter `title`, else the text of
the first level-1 heading (`# Title`), else the file name.

## The plan

```
$ merlin export md docs/files.md --plan
docs/files.md                          8 KB   entry
├─ docs/files/phone-files.jpg         33 KB   image
├─ docs/files/phone-image-viewer.jpg  59 KB   image
├─ docs/files/phone-stl-viewer.jpg    25 KB   image
├─ terminal.md                                cut: not followed (--follow)
├─ commits.md                                 cut: not followed (--follow)
└─ export.md                                  cut: not followed (--follow)
4 files, 126 KB · 3 links cut · renderer 290 KB
```

Every exported file with its size and kind, under the document that first
reached it, then the links each document cut, as written in the markdown.
Paths are relative to the repository root (or the entry's directory).
Kinds: `entry`, `argument` (another document you named), `link` (reached
by `--follow`, `link (via name.md)` when not from the entry), `image`,
`include`. The last line counts the files, their size, the distinct cut
targets, and the renderer that goes with the site (`mermaid +2.8 MB` when
a page has a diagram).

## The JSON plan (version 1, stable)

`--json` prints the same plan for scripts. This is a stable interface:
fields are only added, never renamed or removed, within version 1. The
plan above as JSON, two of its four files and one of its three cuts shown:

```json
{
  "version": 1,
  "entry": "docs/files.md",
  "boundary": {"kind": "git", "root": "/home/me/merlin"},
  "files": [
    {"path": "docs/files.md", "source": "/home/me/merlin/docs/files.md",
     "output": "files.html", "kind": "entry", "bytes": 8484, "via": null},
    {"path": "docs/files/phone-files.jpg",
     "source": "/home/me/merlin/docs/files/phone-files.jpg",
     "output": "files/phone-files.jpg", "kind": "image", "bytes": 33955,
     "via": "docs/files.md"}
  ],
  "cut": [
    {"target": "terminal.md", "resolved": "/home/me/merlin/docs/terminal.md",
     "from": "docs/files.md", "kind": "link", "reason": "not_followed"}
  ],
  "totals": {"files": 4, "bytes": 128769, "cut": 3,
             "renderer_bytes": 296448, "site_bytes": 425217},
  "out": null
}
```

| Key | Meaning |
|---|---|
| `version` | `1` |
| `entry` | the entry's `path` |
| `boundary.kind` | `git` (the entry's repository) or `directory` (no repository) |
| `boundary.root` | the absolute root of the boundary |
| `files[]` | every exported file, in walk order (breadth first) |
| `files[].path` | relative to the boundary root; absolute for an included file outside it |
| `files[].source` | the real absolute path |
| `files[].output` | the path inside the site |
| `files[].kind` | `entry`, `document` (named on the command line, or an included markdown file), `link`, `image`, `file` (an include) |
| `files[].bytes` | the source size |
| `files[].via` | the `path` of the document that first reached it, `null` for named documents and unlinked includes |
| `cut[]` | the cut links, by document then in link order; a target cut twice in one document is listed once |
| `cut[].target` | the link as written |
| `cut[].resolved` | the absolute path it resolves to, `null` when it has none (an unsupported scheme) |
| `cut[].from` | the `path` of the document holding it |
| `cut[].kind` | `link` or `image` |
| `cut[].reason` | one of the reasons in the table above |
| `totals.files`, `totals.bytes` | the exported sources |
| `totals.cut` | distinct cut targets |
| `totals.renderer_bytes` | the renderer copied with the site (`mermaid.min.js` included when needed) |
| `totals.site_bytes` | `bytes + renderer_bytes`, an estimate of the site |
| `out` | the absolute output directory once written, else `null` |

With `--out`, `--json` prints this JSON with `out` set; the text mode
prints the plan, then `Wrote N files (SIZE) to DIR`.

## The site

- **The tree is kept** from the nearest common directory of the exported
  files, so the site reads like the source.
- **One `.html` page per document**, named like the source (`a.md`
  becomes `a.html`, or `a.md.html` when that name is taken).
- **`index.html`** opens the entry (a redirect page, unless the entry is
  `index.md` at the site root).
- **No name starts with `.` or `_`**, so a sync that skips hidden files
  takes everything: `_posts/a.md` becomes `x_posts/a.html`, `.github/x.png`
  becomes `x.github/x.png`, and a collision adds `-2`, `-3`... Links follow
  the renames.
- **`merlin-assets/`** holds the renderer: the shared markdown renderer
  and its stylesheet, the colour tokens, marked, highlight.js and its
  theme, the Geist fonts, Mermaid only when a page has a diagram, and
  `manifest.js`, the list of what was exported.

Each page carries its markdown and renders it in the browser with the
same code as the Files page. **No request leaves the site**: every asset
is local, no CDN, no font service. A page also works opened straight from
disk (`file://`). It needs JavaScript.

**An exported page never points to a file that was not exported.** Every
link and image of the rendered page is checked against `manifest.js`: a
link to anything else keeps its text without the link, an image becomes
its alt text, and any other reference (raw HTML, a Mermaid `click`, a CSS
`url()`) is removed. Reference links, links inside raw HTML and links
written in ways the export's own reading missed are all caught there.

A click or a tap on an image or a Mermaid diagram opens it full screen,
with previous and next, exactly as on the Files page (see
[Files](files.md#open-and-read-files)): the arrows, the keyboard or a
swipe move, Escape, a click beside it or the back gesture closes it.
**Open original** opens the exported image file itself. The viewer shows
only images the page already displays, so it never reaches outside the
site either.

Two things the export leaves to you: an image written with an
`http(s)://` URL is loaded from its server, as on the Files page, and raw
HTML event handlers (`onclick`...) are kept as written: the documents are
your own.
