"""The colour tokens have one definition and the markdown rules one home.

`static/theme.css` holds the `:root` tokens, every page that links
`dashboard.css` links it just before, and `merlin export md` copies it. The
`.markdown-body` and mermaid rules live in `files/static/markdown-render.css`,
shared by the Files page and the exported pages, never in `files.css`.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

THEME_LINK = '<link rel="stylesheet" href="/static/theme.css">'
DASHBOARD_LINK = '<link rel="stylesheet" href="/static/dashboard.css">'


def _sources(*suffixes: str) -> list[Path]:
    skip = {".venv", "node_modules", "vendor", ".git"}
    return [
        p
        for p in ROOT.rglob("*")
        if p.suffix in suffixes and not skip.intersection(p.relative_to(ROOT).parts)
    ]


def test_theme_css_defines_the_tokens():
    css = (ROOT / "static/theme.css").read_text()
    assert ":root {" in css
    for token in ("--bg-primary", "--text-primary", "--border", "--accent-green"):
        assert f"{token}:" in css


def test_no_other_stylesheet_or_template_defines_the_tokens():
    defining = [
        str(p.relative_to(ROOT))
        for p in _sources(".css", ".html")
        if re.search(r"--bg-primary\s*:", p.read_text(errors="replace"))
    ]
    assert defining == ["static/theme.css"]


def test_every_page_linking_dashboard_css_links_theme_css_just_before():
    linking = [
        p for p in _sources(".html") if DASHBOARD_LINK in p.read_text(errors="replace")
    ]
    assert {str(p.relative_to(ROOT)) for p in linking} >= {
        "templates/base.html",
        "app/templates/player.html",
    }
    for page in linking:
        lines = [line.strip() for line in page.read_text().splitlines()]
        at = lines.index(DASHBOARD_LINK)
        assert lines[at - 1] == THEME_LINK, page


def test_login_page_takes_the_tokens_from_theme_css():
    html = (ROOT / "templates/login.html").read_text()
    assert THEME_LINK in html
    assert ":root" not in html


def test_markdown_rules_live_only_in_the_shared_stylesheet():
    shared = (ROOT / "files/static/markdown-render.css").read_text()
    assert ".markdown-body {" in shared
    assert ".mermaid-diagram {" in shared
    assert "@media (max-width: 768px)" in shared
    files_css = (ROOT / "files/static/files.css").read_text()
    assert ".markdown-body" not in files_css
    assert ".mermaid" not in files_css


def test_files_page_loads_the_shared_renderer_before_its_own_code():
    html = (ROOT / "files/templates/files.html").read_text()
    assert html.index("/static/files/markdown-render.css") < html.index(
        "/static/files/files.css"
    )
    assert html.index("/static/vendor/marked.min.js") < html.index(
        "/static/files/markdown-render.js"
    )
    assert html.index("/static/files/markdown-render.js") < html.index(
        "/static/files/files.js"
    )
