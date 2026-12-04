"""The vendored mermaid carries Merlin's one patch (docs/dev/markdown-export.md).

Mermaid wraps an HTML label only when its measured width equals the wrapping
width exactly; on a screen scaled by 133 % or 175 % the measure is a hair off,
the label stays on one line and its box clips it. A mermaid upgrade must carry
the patch again.
"""

from pathlib import Path

BUNDLE = Path(__file__).resolve().parents[2] / "static/vendor/mermaid.min.js"


def test_a_label_near_the_wrapping_width_wraps():
    source = BUNDLE.read_text()
    assert source.count("Math.abs(d.width-r)<1&&(") == 1
    assert "d.width===r&&(" not in source
