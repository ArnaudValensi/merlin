"""The walk and the plan of a markdown export.

``build_plan(documents, follow, exclude, include)`` reads the documents, finds
their images and links with markdown-it-py (CommonMark plus the GFM table and
strikethrough rules, so reference links, autolinks and code behave like a real
parser), and decides for every local target whether it goes in the export or
is cut, and why. The boundary is the entry's git repository (a submodule or a
nested repository is another one, git-ignored files are cut), or the entry's
directory when it is in no repository. Identity and the boundary use real
paths, so a symlink that leaves the repository is outside it.

The ``Plan`` carries every embedded file with its output name in the site
(``to_json`` is the stable ``--plan --json`` interface, version 1) and every
cut link with its reason (``to_text`` is the tree ``--plan`` prints). Nothing
here prints, parses arguments or writes: ``site.write_site`` writes.
"""

from __future__ import annotations

import os
import posixpath
import re
import subprocess
from collections import deque
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import unquote

from markdown_it import MarkdownIt

from lib.frontmatter import parse_frontmatter

from . import assets

JSON_VERSION = 1

REASONS = {
    "outside_repository": "outside the repository",
    "outside_directory": "outside the directory",
    "git_ignored": "ignored by git",
    "not_markdown": "not a markdown file",
    "not_followed": "not followed",
    "missing": "missing",
    "directory": "directory",
    "excluded": "excluded",
    "unsupported_link": "unsupported link",
}
# Reasons an --include lifts, and the hint the text tree adds to them.
INCLUDABLE = {"outside_repository", "outside_directory", "git_ignored", "not_markdown"}

_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_EXTERNAL_LINK = re.compile(r"^(https?:|mailto:)", re.IGNORECASE)
_EXTERNAL_IMAGE = re.compile(r"^(https?:|data:)", re.IGNORECASE)


class UsageError(Exception):
    """A usage error: the CLI prints it on one line and exits 2."""


def is_markdown(name: str) -> bool:
    lower = name.lower()
    return lower.endswith(".md") or lower.endswith(".markdown")


def human_size(n: int) -> str:
    """1024-based: B and KB whole, MB with one decimal."""
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{round(n / 1024)} KB"
    return f"{n / (1024 * 1024):.1f} MB"


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


class _Parser(MarkdownIt):
    """CommonMark plus the GFM table and strikethrough rules. Every target is
    reported, `javascript:` and `file:` included: the walk cuts them by name
    instead of markdown-it dropping them silently."""

    def __init__(self) -> None:
        super().__init__("commonmark")
        self.enable(["table", "strikethrough"])

    def validateLink(self, url: str) -> bool:
        return True


_MD = _Parser()


@dataclass
class Ref:
    """A target found in a document: `raw` as the parser gives it (markdown
    targets percent-encoded by markdown-it, HTML attributes unescaped)."""

    kind: str  # "link" or "image"
    raw: str


# Elements whose content a browser reads as text, never as tags.
_RAW_TEXT = (
    "script",
    "style",
    "xmp",
    "iframe",
    "noembed",
    "noframes",
    "textarea",
    "title",
)


class _TagScan(HTMLParser):
    """One pass over a piece of raw HTML: the `src`/`href` of its tags, up to
    the first element whose content is raw text (where the scan stops)."""

    def __init__(self, text: str) -> None:
        super().__init__(convert_charrefs=True)
        self._line_starts = [0] + [i + 1 for i, c in enumerate(text) if c == "\n"]
        self.refs: list[Ref] = []
        self.raw_open: tuple[str, int] | None = None  # (element, offset after its tag)

    def handle_starttag(self, tag, attrs) -> None:
        if self.raw_open is not None:
            return
        for name, value in attrs:
            if value is None:
                continue
            if name == "src":
                self.refs.append(Ref("image", value))
            elif name == "href":
                self.refs.append(Ref("link", value))
        if tag in _RAW_TEXT:
            line, col = self.getpos()
            start = self._line_starts[line - 1] + col
            self.raw_open = (tag, start + len(self.get_starttag_text() or ""))

    def handle_startendtag(self, tag, attrs) -> None:
        # `<script/>` still opens a script in HTML: the slash is ignored.
        self.handle_starttag(tag, attrs)


class _HtmlRefs:
    """The `src` (an image) and `href` (a link) attributes of the raw HTML of
    one document, read as a browser does: quoted values, comments and the
    text of script, style, textarea... are not tags.

    The raw text state carries from one raw HTML token to the next, because
    markdown-it splits inline HTML into separate tags: `<script>` and an
    `<img>` written in its text arrive as two tokens, and the markdown in
    between renders inside that text too (`in_raw_text`)."""

    def __init__(self) -> None:
        self.raw: str | None = None

    @property
    def in_raw_text(self) -> bool:
        return self.raw is not None

    def take(self, content: str) -> list[Ref]:
        refs: list[Ref] = []
        pos = 0
        while pos < len(content):
            if self.raw is not None:
                # Raw text ends at `</name` followed by a space, `/` or `>`.
                end = re.compile(rf"</{self.raw}(?=[\s/>])", re.IGNORECASE).search(
                    content, pos
                )
                if end is None:
                    return refs
                close = content.find(">", end.end())
                if close == -1:
                    return refs
                self.raw = None
                pos = close + 1
                continue
            scan = _TagScan(content[pos:])
            scan.feed(content[pos:])
            scan.close()
            refs.extend(scan.refs)
            if scan.raw_open is None:
                break
            self.raw = scan.raw_open[0]
            pos += scan.raw_open[1]
        return refs


def extract(body: str) -> tuple[list[Ref], bool]:
    """The links and images of a markdown body in document order, and whether
    it has a mermaid fence."""
    refs: list[Ref] = []
    mermaid = False

    html_parser = _HtmlRefs()

    def walk(tokens) -> None:
        nonlocal mermaid
        for token in tokens:
            if token.type in ("link_open", "image") and html_parser.in_raw_text:
                # Rendered inside a script, a style, a comment...: text.
                continue
            if token.type == "link_open":
                refs.append(Ref("link", str(token.attrs.get("href", ""))))
            elif token.type == "image":
                refs.append(Ref("image", str(token.attrs.get("src", ""))))
                # Its children are the parsed alt text, which renders as the
                # plain `alt` attribute: nothing in it is a link or an image.
                continue
            elif token.type in ("html_inline", "html_block"):
                refs.extend(html_parser.take(token.content))
            elif token.type == "fence":
                if (token.info.strip().split() or [""])[0] == "mermaid":
                    mermaid = True
            if token.children:
                walk(token.children)

    walk(_MD.parse(body))
    return refs, mermaid


def _first_h1(body: str) -> str | None:
    tokens = _MD.parse(body)
    for i, token in enumerate(tokens):
        if token.type == "heading_open" and token.tag == "h1" and i + 1 < len(tokens):
            inline = tokens[i + 1]
            text = "".join(
                c.content
                for c in (inline.children or [])
                if c.type in ("text", "code_inline")
            )
            return text.strip() or None
    return None


# ---------------------------------------------------------------------------
# The plan
# ---------------------------------------------------------------------------


@dataclass
class PlanFile:
    path: str  # relative to the boundary root, absolute outside it
    source: str  # real absolute path
    kind: str  # entry, document, link, image, file
    bytes: int
    via: str | None
    origin: str | None = None  # "argument" or "include" for explicit files
    output: str = ""  # path inside the site
    site_path: str = ""  # path relative to the site root, before renaming
    # Pages only:
    body: str | None = None  # the markdown, frontmatter removed
    title: str = ""
    mermaid: bool = False
    aliases: dict[str, str] = field(default_factory=dict)  # target -> site path
    mmd: list[str] = field(default_factory=list)  # site paths of its .mmd images
    mmd_sources: set[str] = field(default_factory=set, repr=False)  # their real paths

    @property
    def page(self) -> bool:
        return self.body is not None

    def to_json(self) -> dict:
        return {
            "path": self.path,
            "source": self.source,
            "output": self.output,
            "kind": self.kind,
            "bytes": self.bytes,
            "via": self.via,
        }


@dataclass
class Cut:
    target: str
    resolved: str | None
    from_: str
    kind: str  # "link" or "image"
    reason: str

    def to_json(self) -> dict:
        return {
            "target": self.target,
            "resolved": self.resolved,
            "from": self.from_,
            "kind": self.kind,
            "reason": self.reason,
        }


@dataclass
class Plan:
    entry: str
    boundary_kind: str  # "git" or "directory"
    boundary_root: str
    files: list[PlanFile]
    cut: list[Cut]
    site_root: str
    mermaid: bool
    out: str | None = None

    @property
    def renderer(self) -> list[tuple[str, str]]:
        return [(name, str(src)) for name, src in assets.renderer_assets(self.mermaid)]

    @property
    def needs_index(self) -> bool:
        return self.files[0].output != "index.html"

    def totals(self) -> dict:
        files_bytes = sum(f.bytes for f in self.files)
        renderer_bytes = assets.asset_bytes(self.mermaid)
        return {
            "files": len(self.files),
            "bytes": files_bytes,
            "cut": len({c.resolved or c.target for c in self.cut}),
            "renderer_bytes": renderer_bytes,
            "site_bytes": files_bytes + renderer_bytes,
        }

    def to_json(self) -> dict:
        return {
            "version": JSON_VERSION,
            "entry": self.entry,
            "boundary": {"kind": self.boundary_kind, "root": self.boundary_root},
            "files": [f.to_json() for f in self.files],
            "cut": [c.to_json() for c in self.cut],
            "totals": self.totals(),
            "out": self.out,
        }

    def to_text(self) -> str:
        return _render_tree(self)


# ---------------------------------------------------------------------------
# The walk
# ---------------------------------------------------------------------------


def _clean_env() -> dict:
    env = dict(os.environ)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX"):
        env.pop(key, None)
    return env


def _git_root(directory: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", directory, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            env=_clean_env(),
        )
    except OSError:
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return os.path.realpath(result.stdout.strip())


def _under(path: str, root: str) -> bool:
    if root == os.sep:
        return True
    return path == root or path.startswith(root + os.sep)


class _Walk:
    def __init__(self, documents, follow, exclude, include, cwd):
        self.cwd = cwd
        self.follow = follow
        self.docs = self._documents(documents)
        self.includes = self._includes(include)
        self.excludes = [self._abs(p) for p in exclude]
        explicit = {real for real, _ in self.docs} | {real for real, _ in self.includes}
        for raw, real in zip(exclude, self.excludes):
            if real in explicit:
                raise UsageError(
                    f"the same path is exported explicitly (a document or --include) and excluded: {raw}"
                )
        self.explicit = explicit

        entry_real = self.docs[0][0]
        root = _git_root(os.path.dirname(entry_real))
        if root is not None:
            self.boundary_kind, self.root = "git", root
        else:
            self.boundary_kind, self.root = "directory", os.path.dirname(entry_real)
        self._ignored: dict[str, bool] = {}
        self._nested: dict[str, bool] = {}

        self.embedded: dict[str, PlanFile] = {}
        self.queue: deque[PlanFile] = deque()
        self.cuts: list[tuple[tuple[int, int], Cut]] = []
        self.deferred: list[tuple[tuple[int, int], Cut]] = []
        self.alias_targets: dict[
            str, dict[str, str]
        ] = {}  # page source -> target -> real

    # -- arguments ----------------------------------------------------------

    def _abs(self, raw: str) -> str:
        return os.path.realpath(os.path.join(self.cwd, os.path.expanduser(raw)))

    def _documents(self, documents) -> list[tuple[str, str]]:
        if not documents:
            raise UsageError("no document given")
        seen: dict[str, str] = {}
        for raw in documents:
            lexical = os.path.join(self.cwd, os.path.expanduser(raw))
            if not os.path.exists(lexical):
                raise UsageError(f"document not found: {raw}")
            if os.path.isdir(lexical):
                raise UsageError(f"a directory, not a markdown document: {raw}")
            if not is_markdown(os.path.basename(lexical)):
                raise UsageError(f"not a markdown document (.md or .markdown): {raw}")
            seen.setdefault(os.path.realpath(lexical), raw)
        return list(seen.items())

    def _includes(self, include) -> list[tuple[str, str]]:
        seen: dict[str, str] = {}
        for raw in include:
            lexical = os.path.join(self.cwd, os.path.expanduser(raw))
            if not os.path.exists(lexical):
                raise UsageError(f"--include not found: {raw}")
            if os.path.isdir(lexical):
                raise UsageError(f"--include takes a file, not a directory: {raw}")
            seen.setdefault(os.path.realpath(lexical), lexical)
        return list(seen.items())

    # -- the boundary -------------------------------------------------------

    def display(self, real: str) -> str:
        if _under(real, self.root) and real != self.root:
            return os.path.relpath(real, self.root).replace(os.sep, "/")
        return real

    def _in_nested_repo(self, real: str) -> bool:
        directory = os.path.dirname(real)
        trail = []
        result = False
        while _under(directory, self.root) and directory != self.root:
            if directory in self._nested:
                result = self._nested[directory]
                break
            trail.append(directory)
            if os.path.exists(os.path.join(directory, ".git")):
                result = True
                break
            directory = os.path.dirname(directory)
        for d in trail:
            self._nested[d] = result
        return result

    def _check_ignored(self, reals: list[str]) -> None:
        """One `git check-ignore` for every new candidate: it respects the
        index, so a tracked file is never reported ignored."""
        todo = [r for r in dict.fromkeys(reals) if r not in self._ignored]
        if not todo:
            return
        rels = [os.path.relpath(r, self.root) for r in todo]
        for r in todo:
            self._ignored[r] = False
        result = subprocess.run(
            ["git", "-C", self.root, "check-ignore", "--stdin", "-z"],
            input="\0".join(rels) + "\0",
            capture_output=True,
            text=True,
            env=_clean_env(),
        )
        if result.returncode not in (0, 1):
            raise RuntimeError(f"git check-ignore failed: {result.stderr.strip()}")
        ignored = {p for p in result.stdout.split("\0") if p}
        for real, rel in zip(todo, rels):
            if rel in ignored:
                self._ignored[real] = True

    def _in_work_tree(self, real: str) -> bool:
        """Under the repository root, in no nested repository or submodule,
        and not in a .git directory (not part of the work tree, and git
        check-ignore never reports it)."""
        if not _under(real, self.root) or real == self.root:
            return False
        if ".git" in os.path.relpath(real, self.root).split(os.sep):
            return False
        return not self._in_nested_repo(real)

    def boundary_reason(self, real: str) -> str | None:
        if self.boundary_kind == "directory":
            return None if _under(real, self.root) else "outside_directory"
        if not self._in_work_tree(real):
            return "outside_repository"
        if self._ignored.get(real):
            return "git_ignored"
        return None

    def excluded(self, real: str) -> bool:
        return any(_under(real, ex) for ex in self.excludes)

    # -- embedding ----------------------------------------------------------

    def embed(
        self, real: str, kind: str, via: str | None, origin: str | None = None
    ) -> PlanFile:
        if real in self.embedded:
            return self.embedded[real]
        if origin == "include":
            kind = (
                "document"
                if is_markdown(real)
                else ("image" if kind == "image" else "file")
            )
        f = PlanFile(
            path=self.display(real),
            source=real,
            kind=kind,
            bytes=os.path.getsize(real),
            via=via,
            origin=origin,
        )
        self.embedded[real] = f
        if kind in ("entry", "document", "link"):
            f.body = ""  # a page: read when walked
            self.queue.append(f)
        return f

    def run(self) -> Plan:
        for i, (real, _raw) in enumerate(self.docs):
            self.embed(real, "entry" if i == 0 else "document", None, "argument")
        include_reals = [real for real, _ in self.includes]
        while True:
            while self.queue:
                self.walk_page(self.queue.popleft())
            rest = [r for r in include_reals if r not in self.embedded]
            if not rest:
                break
            self.embed(rest[0], "file", None, "include")

        # Links whose fate depended on the whole walk: a non-markdown file or
        # an unfollowed document is not cut when it went in anyway.
        for key, cut in self.deferred:
            if cut.resolved not in self.embedded:
                self.cuts.append((key, cut))
        self.cuts.sort(key=lambda item: item[0])
        # A target cut twice in one document is listed once, where it is first
        # written (decision 21: once per document).
        seen: set[tuple[str, str]] = set()
        unique = []
        for key, cut in self.cuts:
            ident = (cut.from_, cut.resolved or cut.target)
            if ident not in seen:
                seen.add(ident)
                unique.append((key, cut))
        self.cuts = unique

        files = list(self.embedded.values())
        site_root = _site_root(files)
        _assign_outputs(files, site_root)
        site_paths = {f.source: f.site_path for f in files}
        for f in files:
            if f.page:
                f.aliases = {
                    target: site_paths[real]
                    for target, real in self.alias_targets.get(f.source, {}).items()
                    if real in site_paths
                }
                f.mmd = sorted(site_paths[r] for r in f.mmd_sources if r in site_paths)
        return Plan(
            entry=files[0].path,
            boundary_kind=self.boundary_kind,
            boundary_root=self.root,
            files=files,
            cut=[cut for _key, cut in self.cuts],
            site_root=site_root,
            # mermaid.min.js goes when a page has a fence or a .mmd image.
            mermaid=any(f.mermaid for f in files),
        )

    def walk_page(self, page: PlanFile) -> None:
        with open(page.source, encoding="utf-8", errors="replace") as fh:
            content = fh.read()
        meta, body = parse_frontmatter(content)
        page.body = body
        title = meta.get("title")
        page.title = (
            (str(title).strip() if title else "")
            or _first_h1(body)
            or os.path.basename(page.source)
        )
        refs, mermaid = extract(body)
        page.mermaid = page.mermaid or mermaid

        resolved = [self.resolve(page, ref) for ref in refs]
        if self.boundary_kind == "git":
            self._check_ignored(
                [
                    real
                    for state, _t, real, _a in resolved
                    if state == "local"
                    and os.path.isfile(real)
                    and self._in_work_tree(real)
                ]
            )

        doc_index = list(self.embedded).index(page.source)
        for order, (ref, (state, target, real, alias)) in enumerate(
            zip(refs, resolved)
        ):
            key = (doc_index, order)
            if state == "keep":
                continue
            if state == "unsupported":
                self.cuts.append(
                    (key, Cut(target, None, page.path, ref.kind, "unsupported_link"))
                )
                continue
            if alias is not None:
                self.alias_targets.setdefault(page.source, {})[alias] = real
            outcome = self.classify(page, ref, real)
            if outcome is None:
                continue
            reason, deferred = outcome
            cut = Cut(target, real, page.path, ref.kind, reason)
            (self.deferred if deferred else self.cuts).append((key, cut))

    def resolve(self, page: PlanFile, ref: Ref) -> tuple[str, str, str, str | None]:
        """(state, target as written, real path, alias key or None).

        state: keep (external, anchor, empty), unsupported, or local."""
        raw = ref.raw.strip()
        target = unquote(raw)
        if not raw:
            return "keep", target, "", None
        if ref.kind == "link" and (raw.startswith("#") or _EXTERNAL_LINK.match(raw)):
            return "keep", target, "", None
        if ref.kind == "image" and _EXTERNAL_IMAGE.match(raw):
            return "keep", target, "", None
        if raw.startswith("//") or _SCHEME.match(raw):
            return "unsupported", target, "", None
        path_part = raw.split("#", 1)[0].split("?", 1)[0]
        path = unquote(path_part)
        if not path:
            return "keep", target, "", None
        alias = path if path.startswith(("/", "~")) else None
        expanded = os.path.expanduser(path)
        if os.path.isabs(expanded):
            lexical = os.path.normpath(expanded)
        else:
            lexical = os.path.normpath(
                os.path.join(os.path.dirname(page.source), expanded)
            )
        return "local", target, os.path.realpath(lexical), alias

    @staticmethod
    def _image_used(page: PlanFile, real: str) -> None:
        """A .mmd used as an image renders as a diagram: the page needs
        mermaid, whatever kind the file was first embedded as."""
        if real.lower().endswith(".mmd"):
            page.mermaid = True
            page.mmd_sources.add(real)

    def classify(self, page: PlanFile, ref: Ref, real: str):
        """None when the target goes in, else (reason, deferred)."""
        if real in self.explicit:
            if ref.kind == "image":
                self._image_used(page, real)
            origin = "argument" if real in dict(self.docs) else "include"
            self.embed(
                real, ref.kind if ref.kind == "image" else "file", page.path, origin
            )
            return None
        if not os.path.exists(real):
            return "missing", False
        if os.path.isdir(real):
            return "directory", False
        if self.excluded(real):
            return "excluded", False
        reason = self.boundary_reason(real)
        if reason:
            return reason, False
        if ref.kind == "image":
            self.embed(real, "image", page.path)
            self._image_used(page, real)
            return None
        if is_markdown(real):
            if self.follow:
                self.embed(real, "link", page.path)
                return None
            return "not_followed", True
        return "not_markdown", True


# ---------------------------------------------------------------------------
# Output names
# ---------------------------------------------------------------------------


def _site_root(files: list[PlanFile]) -> str:
    """The nearest common directory of the embedded files."""
    return os.path.commonpath([os.path.dirname(f.source) for f in files])


def _safe(segment: str) -> str:
    """No output name starts with `.` or `_`: the share script skips them."""
    return "x" + segment if segment.startswith((".", "_")) else segment


def _numbered(name: str, n: int, directory: bool) -> str:
    if directory:
        return f"{name}-{n}"
    stem, ext = posixpath.splitext(name)
    if not stem:  # a name like "x" after the prefix never gets here, but be safe
        stem, ext = name, ""
    return f"{stem}-{n}{ext}"


def _candidates(name: str, directory: bool, page: bool):
    """The output names to try for a source entry, in order."""
    if page:
        stem = name[: name.rfind(".")]
        yield _safe(stem) + ".html"
        base = _safe(name) + ".html"
    else:
        base = _safe(name)
    yield base
    n = 2
    while True:
        yield _numbered(base, n, directory)
        n += 1


def _assign_outputs(files: list[PlanFile], site_root: str) -> None:
    """Give every file its site path (relative to the site root) and its
    output path: segments starting with `.` or `_` get an `x` prefix, pages
    end in `.html` (`a.md.html` when `a.html` is taken), a collision adds
    `-2`, `-3`... before the extension. At the site root `merlin-assets` is
    reserved, and so is `index.html` unless the entry's page takes it."""
    entry = files[0]
    by_rel: dict[str, PlanFile] = {}
    for f in files:
        f.site_path = os.path.relpath(f.source, site_root).replace(os.sep, "/")
        by_rel[f.site_path] = f

    # The source tree of what is embedded: directory -> {child name: is dir}.
    children: dict[str, dict[str, bool]] = {}
    for rel in by_rel:
        parts = rel.split("/")
        for depth in range(len(parts)):
            parent = "/".join(parts[:depth])
            children.setdefault(parent, {})[parts[depth]] = depth < len(parts) - 1

    out_dirs = {"": ""}
    for parent in sorted(children, key=lambda p: (p.count("/") if p else -1, p)):
        out_parent = out_dirs[parent]
        taken: set[str] = set()
        entry_takes_index = False
        if parent == "":
            # Reserved at the root: the assets, and index.html, which is the
            # entry's own page when it is index.md at the root, else the
            # redirect to it.
            taken.update({assets.ASSETS_DIR, "index.html"})
            if "/" not in entry.site_path:
                stem = entry.site_path[: entry.site_path.rfind(".")]
                entry_takes_index = _safe(stem) + ".html" == "index.html"

        def rel_of(name: str) -> str:
            return f"{parent}/{name}" if parent else name

        def priority(item):
            name, is_dir = item
            f = None if is_dir else by_rel[rel_of(name)]
            if f is entry and entry_takes_index:
                return (0, name)
            renamed = _safe(name) != name or (f is not None and f.page)
            return (2 if renamed else 1, name)

        for name, is_dir in sorted(children[parent].items(), key=priority):
            f = None if is_dir else by_rel[rel_of(name)]
            if f is entry and entry_takes_index:
                candidate = "index.html"
            else:
                for candidate in _candidates(name, is_dir, f is not None and f.page):
                    if candidate not in taken:
                        break
            taken.add(candidate)
            out = f"{out_parent}/{candidate}" if out_parent else candidate
            if is_dir:
                out_dirs[rel_of(name)] = out
            elif f is not None:
                f.output = out


# ---------------------------------------------------------------------------
# The text tree
# ---------------------------------------------------------------------------


def _label(f: PlanFile, entry: PlanFile) -> str:
    if f.kind == "entry":
        return "entry"
    if f.kind in ("document", "file"):
        return "argument" if f.origin == "argument" else "include"
    if f.kind == "link" and f.via is not None and f.via != entry.path:
        return f"link (via {posixpath.basename(f.via)})"
    return f.kind


def _cut_label(c: Cut) -> str:
    text = "cut: " + REASONS[c.reason]
    if c.reason in INCLUDABLE:
        text += " (--include to add it)"
    elif c.reason == "not_followed":
        text += " (--follow)"
    return text


def _render_tree(plan: Plan) -> str:
    entry = plan.files[0]
    kids: dict[str | None, list[PlanFile]] = {}
    for f in plan.files:
        kids.setdefault(f.via, []).append(f)
    cuts: dict[str, list[Cut]] = {}
    for c in plan.cut:
        cuts.setdefault(c.from_, []).append(c)

    rows: list[tuple[str, str, str]] = []  # (left, size, label)

    # Depth first with an explicit stack: a chain of followed documents can
    # be deeper than Python's recursion limit.
    stack: list[tuple[PlanFile | Cut, str, str]] = [
        (f, "", "") for f in reversed(kids.get(None, []))
    ]
    while stack:
        item, prefix, connector = stack.pop()
        if isinstance(item, Cut):
            rows.append((prefix + connector + item.target, "", _cut_label(item)))
            continue
        rows.append(
            (
                prefix + connector + item.path,
                human_size(item.bytes),
                _label(item, entry),
            )
        )
        if not item.page:
            continue
        child_prefix = prefix + (
            "" if not connector else ("│  " if connector == "├─ " else "   ")
        )
        children: list[PlanFile | Cut] = [
            *kids.get(item.path, []),
            *cuts.get(item.path, []),
        ]
        for i in reversed(range(len(children))):
            last = i == len(children) - 1
            stack.append((children[i], child_prefix, "└─ " if last else "├─ "))

    width = max(len(left) for left, _s, _l in rows)
    size_width = max(len(size) for _left, size, _l in rows)
    lines = [
        f"{left:<{width}}  {size:>{size_width}}   {label}".rstrip()
        for left, size, label in rows
    ]
    totals = plan.totals()
    count = totals["files"]
    cut = totals["cut"]
    renderer = assets.asset_bytes(False)
    summary = (
        f"{count} file{'s' if count != 1 else ''}, {human_size(totals['bytes'])}"
        f" · {cut} link{'s' if cut != 1 else ''} cut"
        f" · renderer {human_size(renderer)}"
    )
    if plan.mermaid:
        summary += f" (mermaid +{human_size(totals['renderer_bytes'] - renderer)})"
    return "\n".join(lines + [summary])


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def build_plan(
    documents: list[str],
    follow: bool = False,
    exclude: list[str] | tuple[str, ...] = (),
    include: list[str] | tuple[str, ...] = (),
    cwd: str | None = None,
) -> Plan:
    """Walk the documents and return the plan. Paths resolve against `cwd`
    (the current directory by default). Raises UsageError on bad arguments."""
    walk = _Walk(
        list(documents), follow, list(exclude), list(include), cwd or os.getcwd()
    )
    return walk.run()
