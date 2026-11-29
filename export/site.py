"""Writing the static site of a plan.

``write_site(plan, out)`` writes into ``out`` (a new or empty directory,
parents created) one page per markdown document, every other embedded file
as it is, ``index.html`` (a redirect to the entry's page, unless that page is
``index.html`` itself) and ``merlin-assets/``: the renderer, ``mermaid.min.js``
only when a page needs it, and ``manifest.js``, the list of what was written
that the export host (``export.js``) checks every reference of a page against.

Nothing is ever overwritten: every file is created exclusively, and a
non-empty ``out`` is refused. No printing, no argument parsing: the CLI and,
later, a route call this.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from . import assets
from .plan import Plan, PlanFile

_TEMPLATES = Path(__file__).resolve().parent / "templates"
_ENV = Environment(
    loader=FileSystemLoader(str(_TEMPLATES)),
    autoescape=select_autoescape(["html"]),
    keep_trailing_newline=True,
)


class SiteError(Exception):
    """The output directory cannot take the site."""


@dataclass
class Written:
    files: int
    bytes: int


def inline_json(value) -> str:
    """JSON safe inside a <script> element: no `<`, `>` or `&` survive, so
    `</script>` or `<!--` in a document cannot close or change the block."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return (
        text.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


def url_path(path: str) -> str:
    """A site path as a URL path, percent-encoded per segment."""
    return "/".join(quote(segment, safe="") for segment in path.split("/"))


def assets_prefix(output: str) -> str:
    """Where merlin-assets/ is seen from a page at `output`."""
    return "../" * output.count("/") + assets.ASSETS_DIR + "/"


def manifest(plan: Plan) -> dict:
    return {"files": {f.site_path: f.output for f in plan.files}}


def _read_text(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def render_page(plan: Plan, f: PlanFile) -> str:
    sources = {g.site_path: g.source for g in plan.files}
    data = {
        "version": 1,
        "path": f.site_path,
        "output": f.output,
        "markdown": f.body or "",
        "mmd": {p: _read_text(sources[p]) for p in f.mmd if p in sources},
        "aliases": dict(f.aliases),
    }
    return _ENV.get_template("page.html").render(
        title=f.title,
        assets=assets_prefix(f.output),
        page_json=Markup(inline_json(data)),
    )


def render_index(plan: Plan) -> str:
    entry = plan.files[0]
    return _ENV.get_template("index.html").render(
        title=entry.title, target=url_path(entry.output)
    )


def render_manifest(plan: Plan) -> str:
    return (
        "/* What this export wrote, by source site path: an exported page links\n"
        "   only to these (merlin export md, export.js). */\n"
        f"window.MERLIN_EXPORT_MANIFEST = {inline_json(manifest(plan))};\n"
    )


def _prepare_out(out: str) -> None:
    if os.path.lexists(out):
        if not os.path.isdir(out) or os.path.islink(out):
            raise SiteError(f"not a directory: {out}")
        if os.listdir(out):
            raise SiteError(
                f"not empty (nothing is ever deleted or overwritten): {out}"
            )
    else:
        os.makedirs(out)


class _Writer:
    def __init__(self, out: str) -> None:
        self.out = out
        self.files = 0
        self.bytes = 0

    def _dest(self, rel: str) -> str:
        dest = os.path.join(self.out, *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        return dest

    def write_bytes(self, rel: str, data: bytes) -> None:
        # "x": created exclusively, an existing file is never overwritten.
        with open(self._dest(rel), "xb") as fh:
            fh.write(data)
        self.files += 1
        self.bytes += len(data)

    def write_text(self, rel: str, text: str) -> None:
        self.write_bytes(rel, text.encode("utf-8"))

    def copy(self, rel: str, source: str) -> None:
        with open(source, "rb") as src, open(self._dest(rel), "xb") as dst:
            while chunk := src.read(1 << 20):
                dst.write(chunk)
                self.bytes += len(chunk)
        self.files += 1


def write_site(plan: Plan, out: str) -> Written:
    """Write the site of `plan` into `out`. Raises SiteError when `out` is
    not a new or empty directory."""
    out = os.path.abspath(out)
    _prepare_out(out)
    writer = _Writer(out)
    for f in plan.files:
        if f.page:
            writer.write_text(f.output, render_page(plan, f))
        else:
            writer.copy(f.output, f.source)
    if plan.needs_index:
        writer.write_text("index.html", render_index(plan))
    prefix = assets.ASSETS_DIR + "/"
    for name, source in assets.renderer_assets(plan.mermaid):
        writer.copy(prefix + name, str(source))
    writer.write_text(prefix + "manifest.js", render_manifest(plan))
    return Written(files=writer.files, bytes=writer.bytes)
