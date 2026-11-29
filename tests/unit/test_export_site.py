"""The site writer of `merlin export md` (export/site.py): what lands in the
output directory, the page and its inline JSON, index.html, the renderer
assets and the manifest, and that nothing is ever overwritten."""

import json
import os
import re

import pytest

from export import assets
from export.cli import main
from export.plan import build_plan
from export.site import (
    SiteError,
    assets_prefix,
    inline_json,
    url_path,
    write_site,
)
from tests.unit.test_export_plan import git, write

PAGE_JSON = re.compile(
    r'<script type="application/json" id="merlin-export-page">(.*?)</script>', re.S
)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    return root


def tree(out) -> set[str]:
    found = set()
    for dirpath, _dirs, files in os.walk(out):
        for name in files:
            found.add(os.path.relpath(os.path.join(dirpath, name), out))
    return found


def page_json(html: str) -> dict:
    blocks = PAGE_JSON.findall(html)
    assert len(blocks) == 1
    return json.loads(blocks[0])


def export(repo, tmp_path, docs, **kw):
    plan = build_plan(docs, cwd=str(repo), **kw)
    out = tmp_path / "site"
    written = write_site(plan, str(out))
    return plan, out, written


class TestWhatIsWritten:
    def test_exactly_the_manifest_outputs_index_and_the_assets(self, repo, tmp_path):
        write(
            repo,
            {
                "docs/a.md": "# A\n\n![i](img/i.png) [b](b.md) [c](c.py)\n",
                "docs/img/i.png": b"png",
                "docs/b.md": "# B\n",
                "docs/c.py": "c",
            },
        )
        plan, out, written = export(repo, tmp_path, ["docs/a.md"], follow=True)
        expected = {f.output for f in plan.files}
        assert expected == {"a.html", "img/i.png", "b.html"}
        expected |= {"index.html", "merlin-assets/manifest.js"}
        expected |= {f"merlin-assets/{n}" for n, _ in assets.renderer_assets(False)}
        assert tree(out) == expected
        assert written.files == len(expected)
        assert written.bytes == sum(os.path.getsize(out / rel) for rel in expected)
        assert (out / "img/i.png").read_bytes() == b"png"

    def test_the_manifest_lists_every_embedded_file_by_source_site_path(
        self, repo, tmp_path
    ):
        write(
            repo,
            {"a.md": "![x](_img/x.png) [b](.notes/b.md)", "_img/x.png": b"x"},
        )
        write(repo, {".notes/b.md": "b"})
        _plan, out, _ = export(repo, tmp_path, ["a.md"], follow=True)
        text = (out / "merlin-assets/manifest.js").read_text()
        prefix = "window.MERLIN_EXPORT_MANIFEST = "
        line = next(line for line in text.splitlines() if line.startswith(prefix))
        manifest = json.loads(line[len(prefix) :].rstrip(";"))
        assert manifest == {
            "files": {
                "a.md": "a.html",
                "_img/x.png": "x_img/x.png",
                ".notes/b.md": "x.notes/b.html",
            }
        }

    def test_no_output_name_starts_with_a_dot_or_an_underscore(self, repo, tmp_path):
        write(
            repo,
            {
                "_posts/a.md": "![g](../.github/x.png) [b](_b.md) [i](__init__.md)",
                ".github/x.png": b"x",
                "_posts/_b.md": "b",
                "_posts/__init__.md": "i",
            },
        )
        _plan, out, _ = export(repo, tmp_path, ["_posts/a.md"], follow=True)
        for rel in tree(out):
            for segment in rel.split(os.sep):
                assert not segment.startswith((".", "_")), rel

    def test_mermaid_goes_only_when_a_page_needs_it(self, repo, tmp_path):
        write(
            repo,
            {
                "plain.md": "[d](d.mmd)",
                "fence.md": "```mermaid\ngraph LR\n  A-->B\n```\n",
                "image.md": "![d](d.mmd)",
                "d.mmd": "graph LR\n  A-->B\n",
            },
        )
        for doc, needed in (
            ("plain.md", False),
            ("fence.md", True),
            ("image.md", True),
        ):
            out = tmp_path / f"site-{doc}"
            write_site(build_plan([doc], cwd=str(repo)), str(out))
            assert (out / "merlin-assets/mermaid.min.js").exists() is needed, doc

    def test_the_four_geist_faces_and_no_nerd_font(self, repo, tmp_path):
        write(repo, {"a.md": "a"})
        _plan, out, _ = export(repo, tmp_path, ["a.md"])
        fonts = sorted(os.listdir(out / "merlin-assets/fonts"))
        assert fonts == [
            "Geist-latin-ext.woff2",
            "Geist-latin.woff2",
            "GeistMono-latin-ext.woff2",
            "GeistMono-latin.woff2",
        ]
        css = (out / "merlin-assets/geist-fonts.css").read_text()
        for ref in re.findall(r"url\(([^)]+)\)", css):
            assert (out / "merlin-assets" / ref).is_file(), ref


class TestThePage:
    def test_the_page_carries_its_markdown_without_frontmatter(self, repo, tmp_path):
        write(
            repo,
            {
                "docs/a.md": "---\ntitle: The <A> page\n---\n# Heading\n\n![i](i.png)\n",
                "docs/i.png": b"i",
            },
        )
        _plan, out, _ = export(repo, tmp_path, ["docs/a.md"])
        html = (out / "a.html").read_text()
        data = page_json(html)
        assert data == {
            "version": 1,
            "path": "a.md",
            "output": "a.html",
            "markdown": "# Heading\n\n![i](i.png)\n",
            "mmd": {},
            "aliases": {},
        }
        assert "<title>The &lt;A&gt; page</title>" in html
        assert "title:" not in html

    def test_a_closing_script_in_the_document_cannot_break_the_block(
        self, repo, tmp_path
    ):
        body = "x </script><script>alert(1)</script> <!-- y & </SCRIPT >\u2028z\n"
        write(repo, {"a.md": body})
        _plan, out, _ = export(repo, tmp_path, ["a.md"])
        html = (out / "a.html").read_text()
        assert page_json(html)["markdown"] == body
        block = PAGE_JSON.search(html).group(1)
        assert "<" not in block and ">" not in block and "&" not in block

    def test_the_title_falls_back_to_the_first_h1_then_the_file_name(
        self, repo, tmp_path
    ):
        write(repo, {"a.md": "text\n\n# The `real` *title*\n", "b.md": "no heading"})
        plan = build_plan(["a.md", "b.md"], cwd=str(repo))
        out = tmp_path / "site"
        write_site(plan, str(out))
        assert "<title>The real title</title>" in (out / "a.html").read_text()
        assert "<title>b.md</title>" in (out / "b.html").read_text()

    def test_the_assets_are_reached_relative_to_the_page(self, repo, tmp_path):
        write(repo, {"a.md": "[b](x/y/b.md)", "x/y/b.md": "b"})
        _plan, out, _ = export(repo, tmp_path, ["a.md"], follow=True)
        deep = (out / "x/y/b.html").read_text()
        for ref in re.findall(r'(?:href|src)="([^"]+)"', deep):
            assert ref.startswith("../../merlin-assets/"), ref
            assert (out / "x/y" / ref).resolve().is_file(), ref
        assert assets_prefix("a.html") == "merlin-assets/"
        assert assets_prefix("x/y/b.html") == "../../merlin-assets/"

    def test_mmd_images_are_inlined_and_aliases_carried(self, repo, tmp_path):
        write(
            repo,
            {
                "a.md": f"![d](d.mmd) ![e]({repo.resolve()}/img/e.png) [l](link.mmd)\n",
                "d.mmd": "graph LR\n  A-->B\n",
                "link.mmd": "graph LR\n  C-->D\n",
                "img/e.png": b"e",
            },
        )
        _plan, out, _ = export(repo, tmp_path, ["a.md"], include=["link.mmd"])
        data = page_json((out / "a.html").read_text())
        # Only the .mmd used as an image is inlined: a linked one is a file.
        assert data["mmd"] == {"d.mmd": "graph LR\n  A-->B\n"}
        assert data["aliases"] == {f"{repo.resolve()}/img/e.png": "img/e.png"}
        assert (out / "link.mmd").is_file()


class TestIndex:
    def test_index_redirects_to_the_entry_percent_encoded(self, repo, tmp_path):
        write(repo, {"my docs/café #1.md": "# Café\n"})
        _plan, out, _ = export(repo, tmp_path, ["my docs/café #1.md"])
        html = (out / "index.html").read_text()
        target = "caf%C3%A9%20%231.html"
        assert f'<meta http-equiv="refresh" content="0; url={target}">' in html
        assert f'<a href="{target}">Café</a>' in html
        assert (out / "café #1.html").is_file()

    def test_an_index_md_entry_at_the_root_is_index_html_itself(self, repo, tmp_path):
        write(repo, {"index.md": "# Home\n[a](a.md)", "a.md": "a"})
        plan, out, _ = export(repo, tmp_path, ["index.md"], follow=True)
        assert not plan.needs_index
        assert page_json((out / "index.html").read_text())["path"] == "index.md"

    def test_a_non_entry_index_md_does_not_take_index_html(self, repo, tmp_path):
        write(repo, {"a.md": "[i](index.md)", "index.md": "# I"})
        _plan, out, _ = export(repo, tmp_path, ["a.md"], follow=True)
        assert "http-equiv" in (out / "index.html").read_text()
        assert page_json((out / "index.md.html").read_text())["path"] == "index.md"


class TestTheOutDirectory:
    def test_parents_are_created_and_an_empty_directory_is_taken(self, repo, tmp_path):
        write(repo, {"a.md": "a"})
        plan = build_plan(["a.md"], cwd=str(repo))
        write_site(plan, str(tmp_path / "deep/er/site"))
        assert (tmp_path / "deep/er/site/a.html").is_file()
        (tmp_path / "empty").mkdir()
        write_site(plan, str(tmp_path / "empty"))
        assert (tmp_path / "empty/index.html").is_file()

    def test_a_non_empty_directory_or_a_file_is_refused_untouched(self, repo, tmp_path):
        write(repo, {"a.md": "a"})
        plan = build_plan(["a.md"], cwd=str(repo))
        busy = tmp_path / "busy"
        busy.mkdir()
        (busy / "a.html").write_text("mine")
        with pytest.raises(SiteError):
            write_site(plan, str(busy))
        assert os.listdir(busy) == ["a.html"]
        assert (busy / "a.html").read_text() == "mine"
        a_file = tmp_path / "file"
        a_file.write_text("f")
        with pytest.raises(SiteError):
            write_site(plan, str(a_file))
        assert a_file.read_text() == "f"


class TestTheCommand:
    def test_out_writes_the_site_and_prints_the_plan_then_a_line(
        self, repo, tmp_path, capsys, monkeypatch
    ):
        write(repo, {"a.md": "# A\n![i](i.png)", "i.png": b"i"})
        monkeypatch.chdir(repo)
        out = tmp_path / "site"
        assert main(["md", "a.md", "--out", str(out)]) == 0
        printed = capsys.readouterr().out.splitlines()
        assert printed[0].startswith("a.md")
        files = tree(out)
        size = sum(os.path.getsize(out / rel) for rel in files)
        from export.plan import human_size

        assert printed[-1] == f"Wrote {len(files)} files ({human_size(size)}) to {out}"

    def test_json_with_out_sets_out(self, repo, tmp_path, capsys, monkeypatch):
        write(repo, {"a.md": "a"})
        monkeypatch.chdir(repo)
        out = tmp_path / "site"
        assert main(["md", "a.md", "--json", "--out", str(out)]) == 0
        data = json.loads(capsys.readouterr().out)
        assert data["out"] == str(out)
        assert (out / "a.html").is_file()

    def test_a_failure_while_writing_exits_1_with_the_message(
        self, repo, tmp_path, capsys, monkeypatch
    ):
        write(repo, {"a.md": "a"})
        monkeypatch.chdir(repo)

        def boom(plan, out):
            raise OSError("disk full")

        monkeypatch.setattr("export.site.write_site", boom)
        assert main(["md", "a.md", "--out", str(tmp_path / "site")]) == 1
        err = capsys.readouterr().err
        assert "failed while writing" in err and "disk full" in err


def test_the_helpers():
    assert url_path("a b/é.html") == "a%20b/%C3%A9.html"
    assert inline_json({"k": "</script>&"}) == '{"k":"\\u003c/script\\u003e\\u0026"}'
