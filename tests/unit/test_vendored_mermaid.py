"""The vendored mermaid carries Merlin's one patch (docs/dev/markdown-export.md).

Mermaid wraps an HTML label only when its measured width equals the wrapping
width exactly; on a screen scaled by 133 % or 175 % the measure is a hair off,
the label stays on one line and its box clips it. The patch, and the vendored
file, come from ``uv run scripts.py vendor-mermaid <version>``
(tools/vendor_mermaid.py); the guard below reads the file through the tool's
own patterns, so the two cannot drift apart. No network here.
"""

import hashlib
import re

import pytest

from tools import vendor_mermaid
from tools.vendor_mermaid import HEADER, PATCHED, UNPATCHED, VENDORED, PatchError, patch

# The two shapes seen upstream, trimmed around the comparison.
MERMAID_11 = (
    'i&&l.attr("class","labelBkg");let d=l.node().getBoundingClientRect();'
    'return d.width===r&&(l.style("display","table"),l.style("white-space","break-spaces"),'
    'l.style("width",r+"px")),c}'
)
MERMAID_12 = (
    "let k=g.node().getBoundingClientRect();"
    'k.width===o?(g.style("display","table"),g.style("white-space","break-spaces"),'
    'g.style("width",o+"px")):g.style("white-space","nowrap");'
)
# Another exact width comparison, without the label style after it.
UNRELATED = "if(a.width===b.width)return;"


def test_the_11_shape_is_patched():
    assert patch(UNRELATED + MERMAID_11) == UNRELATED + MERMAID_11.replace(
        "d.width===r&&(", "Math.abs(d.width-r)<1&&("
    )


def test_the_12_shape_is_patched():
    assert (
        patch(MERMAID_12 + UNRELATED)
        == MERMAID_12.replace("k.width===o?(", "Math.abs(k.width-o)<1?(") + UNRELATED
    )


def test_a_patched_source_reads_as_patched_only():
    for source in (MERMAID_11, MERMAID_12):
        patched = patch(source)
        assert len(PATCHED.findall(patched)) == 1
        assert UNPATCHED.findall(patched) == []


@pytest.mark.parametrize(
    "source",
    [
        UNRELATED,
        "",
        MERMAID_11 + MERMAID_12,
        MERMAID_11 + MERMAID_11,
        patch(MERMAID_11),
    ],
    ids=["unrelated", "empty", "both-shapes", "twice", "already-patched"],
)
def test_zero_or_several_matches_are_refused(source):
    with pytest.raises(PatchError, match="exactly one"):
        patch(source)


def test_the_command_writes_the_header_and_the_patched_bundle(
    tmp_path, monkeypatch, capsys
):
    upstream = MERMAID_11.encode()
    monkeypatch.setattr(vendor_mermaid, "download", lambda version: upstream)
    dest = tmp_path / "mermaid.min.js"
    assert vendor_mermaid.main("11.13.0", dest) == 0
    written = dest.read_bytes()
    assert written == (HEADER.format(version="11.13.0") + patch(MERMAID_11)).encode()
    out = capsys.readouterr().out
    assert "mermaid 11.13.0" in out
    assert hashlib.sha256(upstream).hexdigest() in out
    assert hashlib.sha256(written).hexdigest() in out


def test_the_command_refuses_and_writes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(vendor_mermaid, "download", lambda version: UNRELATED.encode())
    dest = tmp_path / "mermaid.min.js"
    dest.write_text("kept")
    assert vendor_mermaid.main("12.9.9", dest) == 1
    assert dest.read_text() == "kept"
    err = capsys.readouterr().err
    assert "found 0" in err and "unchanged" in err


def test_a_version_that_is_not_one_is_refused(tmp_path, capsys):
    assert vendor_mermaid.main("latest", tmp_path / "mermaid.min.js") == 2
    assert not (tmp_path / "mermaid.min.js").exists()


def test_the_vendored_file_is_patched_once_under_its_header():
    source = VENDORED.read_text(encoding="utf-8")
    first = source.splitlines()[0]
    version = re.search(r"mermaid (\S+) ", first)
    assert version, first
    header = HEADER.format(version=version[1])
    assert source.startswith(header)
    body = source[len(header) :]
    assert len(PATCHED.findall(body)) == 1
    assert UNPATCHED.findall(body) == []
