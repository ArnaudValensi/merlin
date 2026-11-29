"""The renderer assets an exported site carries in ``merlin-assets/``.

Copied from ``paths.app_dir()``, so an installed Merlin exports exactly as a
checkout does. ``mermaid.min.js`` goes only when a page needs it. The Nerd
Font files are never copied: only the four Geist faces ``geist-fonts.css``
references.
"""

from __future__ import annotations

from pathlib import Path

import paths

ASSETS_DIR = "merlin-assets"

# (path inside merlin-assets/, path relative to the app directory)
RENDERER_ASSETS: tuple[tuple[str, str], ...] = (
    ("markdown-render.js", "files/static/markdown-render.js"),
    ("markdown-render.css", "files/static/markdown-render.css"),
    ("theme.css", "static/theme.css"),
    ("export.js", "export/static/export.js"),
    ("export.css", "export/static/export.css"),
    ("marked.min.js", "static/vendor/marked.min.js"),
    ("highlight.min.js", "static/vendor/highlight.min.js"),
    (
        "hljs-github-dark-dimmed.min.css",
        "static/vendor/hljs-github-dark-dimmed.min.css",
    ),
    ("geist-fonts.css", "static/vendor/geist-fonts.css"),
    ("fonts/Geist-latin.woff2", "static/vendor/fonts/Geist-latin.woff2"),
    ("fonts/Geist-latin-ext.woff2", "static/vendor/fonts/Geist-latin-ext.woff2"),
    ("fonts/GeistMono-latin.woff2", "static/vendor/fonts/GeistMono-latin.woff2"),
    (
        "fonts/GeistMono-latin-ext.woff2",
        "static/vendor/fonts/GeistMono-latin-ext.woff2",
    ),
)

MERMAID_ASSET: tuple[str, str] = ("mermaid.min.js", "static/vendor/mermaid.min.js")


def renderer_assets(mermaid: bool) -> list[tuple[str, Path]]:
    """The assets to copy, as (path inside merlin-assets/, source file)."""
    root = paths.app_dir()
    chosen = list(RENDERER_ASSETS) + ([MERMAID_ASSET] if mermaid else [])
    return [(name, root / source) for name, source in chosen]


def asset_bytes(mermaid: bool) -> int:
    return sum(source.stat().st_size for _name, source in renderer_assets(mermaid))
