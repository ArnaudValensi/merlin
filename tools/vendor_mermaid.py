"""Vendor mermaid.min.js from npm, with Merlin's one patch.

Run through the task runner: ``uv run scripts.py vendor-mermaid <version>``.

Mermaid wraps an HTML label only when its measured width equals the wrapping
width exactly (``addHtmlSpan``: ``X.width===Y``). On a screen or zoom scaled by
133 % or 175 % Chromium measures a hair off (200.0078), the label stays on one
line and its box clips it. The patch turns that one comparison into
``Math.abs(X.width-Y)<1``; nothing else in the bundle changes. The pattern is
anchored on what follows the comparison (the label's ``display: table`` style),
which both shapes seen upstream share: 11.13 ``d.width===r&&(l.style(...`` and
12.x ``k.width===o?(g.style(...``. Zero or several matches means the upstream
code changed: the command refuses, and a person must look.

``tests/unit/test_vendored_mermaid.py`` checks the vendored file with the same
patterns, so the guard and this tool cannot drift apart. Standard library
only: this file is a development tool, it does not ship with the app.
"""

import hashlib
import io
import re
import sys
import tarfile
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDORED = ROOT / "static/vendor/mermaid.min.js"
TARBALL_URL = "https://registry.npmjs.org/mermaid/-/mermaid-{version}.tgz"
BUNDLE_MEMBER = "package/dist/mermaid.min.js"

# A minified identifier, matched only from its start: the lookbehind keeps the
# scan linear over the bundle's long identifier-like runs (embedded data).
_ID = r"(?<![\w$])[\w$]+"
_TAIL = r'(?P<tail>(?:&&|\?)\([\w$]+\.style\("display","table"\))'

# The comparison as upstream writes it, and as the patch leaves it.
UNPATCHED = re.compile(rf"(?P<measured>{_ID})\.width===(?P<limit>[\w$]+){_TAIL}")
PATCHED = re.compile(
    rf"Math\.abs\((?P<measured>{_ID})\.width-(?P<limit>[\w$]+)\)<1{_TAIL}"
)

HEADER = (
    "/* mermaid {version} (npm package/dist/mermaid.min.js) with one Merlin patch,\n"
    "   written by `uv run scripts.py vendor-mermaid {version}` (see\n"
    "   docs/dev/markdown-export.md): an HTML label wraps when its measured width\n"
    "   is within 1px of the wrapping width, not only exactly equal. */\n"
)

VERSION = re.compile(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?")


class PatchError(Exception):
    """The upstream code no longer matches the patch exactly once."""


def patch(source: str) -> str:
    """Return ``source`` with its one exact width comparison made tolerant."""
    matches = list(UNPATCHED.finditer(source))
    if len(matches) != 1:
        raise PatchError(
            f"expected exactly one label width comparison to patch, found {len(matches)}: "
            "the upstream code changed, read mermaid's addHtmlSpan and update "
            "tools/vendor_mermaid.py"
        )
    m = matches[0]
    replaced = f"Math.abs({m['measured']}.width-{m['limit']})<1{m['tail']}"
    return source[: m.start()] + replaced + source[m.end() :]


def vendored(version: str, upstream: str) -> str:
    """The file Merlin vendors: the header, then the patched upstream bundle."""
    return HEADER.format(version=version) + patch(upstream)


def download(version: str) -> bytes:
    """``package/dist/mermaid.min.js`` of the npm tarball of ``version``."""
    url = TARBALL_URL.format(version=version)
    with urllib.request.urlopen(url, timeout=120) as response:
        tarball = response.read()
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as archive:
        member = archive.extractfile(BUNDLE_MEMBER)
        if member is None:
            raise PatchError(f"{BUNDLE_MEMBER} is not a file in {url}")
        return member.read()


def main(version: str, dest: Path = VENDORED) -> int:
    if not VERSION.fullmatch(version):
        print(
            f"error: {version!r} is not a mermaid version such as 11.13.0",
            file=sys.stderr,
        )
        return 2
    print(f"mermaid {version}: downloading {TARBALL_URL.format(version=version)}")
    try:
        upstream = download(version)
        written = vendored(version, upstream.decode("utf-8")).encode("utf-8")
    except (
        PatchError,
        urllib.error.URLError,
        tarfile.TarError,
        UnicodeDecodeError,
    ) as err:
        print(f"error: mermaid {version}: {err}", file=sys.stderr)
        print(f"{dest} is unchanged.", file=sys.stderr)
        return 1
    dest.write_bytes(written)
    print(f"upstream sha256 {hashlib.sha256(upstream).hexdigest()}")
    print(f"written  sha256 {hashlib.sha256(written).hexdigest()}  {dest}")
    return 0
