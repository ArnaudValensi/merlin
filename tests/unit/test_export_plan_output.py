"""The plan's output names and its two forms: the `--plan --json` interface
(version 1, pinned by a golden test) and the text tree `--plan` prints."""

import json

import pytest

from export import assets
from export.plan import build_plan
from tests.unit.test_export_plan import git, write

RENDERER = 215040  # pinned sizes: the golden tests must not follow the vendor files
MERMAID = 2936013


@pytest.fixture(autouse=True)
def pinned_asset_sizes(monkeypatch):
    monkeypatch.setattr(
        assets, "asset_bytes", lambda mermaid: RENDERER + (MERMAID if mermaid else 0)
    )


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    return root


def outputs(plan) -> dict[str, str]:
    return {f.site_path: f.output for f in plan.files}


# ---------------------------------------------------------------------------
# Output names
# ---------------------------------------------------------------------------


class TestOutputNames:
    def test_the_tree_is_kept_from_the_nearest_common_directory(self, repo):
        write(
            repo,
            {
                "docs/guide/a.md": "![i](img/i.png) [b](../ref/b.md)\n",
                "docs/guide/img/i.png": b"i",
                "docs/ref/b.md": "b",
            },
        )
        plan = build_plan(["docs/guide/a.md"], follow=True, cwd=str(repo))
        assert plan.site_root == str((repo / "docs").resolve())
        assert outputs(plan) == {
            "guide/a.md": "guide/a.html",
            "guide/img/i.png": "guide/img/i.png",
            "ref/b.md": "ref/b.html",
        }
        assert plan.needs_index

    def test_a_single_document_sits_at_the_site_root(self, repo):
        write(repo, {"docs/deep/a.md": "a"})
        plan = build_plan(["docs/deep/a.md"], cwd=str(repo))
        assert outputs(plan) == {"a.md": "a.html"}

    def test_a_taken_page_name_becomes_md_html(self, repo):
        write(
            repo,
            {
                "a.md": "[x](a.html) [b](b.md)\n",
                "a.html": "<p>",
                "b.md": "b",
                "b.html": "<p>",
            },
        )
        plan = build_plan(["a.md", "b.md"], include=["a.html", "b.html"], cwd=str(repo))
        assert outputs(plan) == {
            "a.md": "a.md.html",
            "a.html": "a.html",
            "b.md": "b.md.html",
            "b.html": "b.html",
        }

    def test_index_html_is_the_redirect_unless_the_entry_takes_it(self, repo):
        write(repo, {"README.md": "[i](index.md)\n", "index.md": "i"})
        plan = build_plan(["README.md"], follow=True, cwd=str(repo))
        assert outputs(plan) == {
            "README.md": "README.html",
            "index.md": "index.md.html",
        }
        assert plan.needs_index
        plan = build_plan(["index.md", "README.md"], cwd=str(repo))
        assert outputs(plan) == {"index.md": "index.html", "README.md": "README.html"}
        assert not plan.needs_index

    def test_an_included_index_html_gives_way_to_the_redirect(self, repo):
        write(repo, {"a.md": "a", "index.html": "<p>"})
        plan = build_plan(["a.md"], include=["index.html"], cwd=str(repo))
        assert outputs(plan) == {"a.md": "a.html", "index.html": "index-2.html"}
        write(repo, {"index.md": "i"})
        plan = build_plan(["index.md"], include=["index.html"], cwd=str(repo))
        assert outputs(plan) == {"index.md": "index.html", "index.html": "index-2.html"}
        assert not plan.needs_index

    def test_dot_and_underscore_segments_get_an_x_prefix(self, repo):
        write(
            repo,
            {
                "a.md": "[p](_posts/p.md) ![g](.github/g.png) [e](_e.md)\n",
                "_posts/p.md": "p",
                ".github/g.png": b"g",
                "_e.md": "e",
            },
        )
        plan = build_plan(
            ["a.md"], follow=True, include=[".github/g.png"], cwd=str(repo)
        )
        assert outputs(plan) == {
            "a.md": "a.html",
            "_posts/p.md": "x_posts/p.html",
            ".github/g.png": "x.github/g.png",
            "_e.md": "x_e.html",
        }

    def test_a_rename_that_collides_adds_a_number(self, repo):
        write(
            repo,
            {
                "a.md": "[p](_posts/p.md) [q](x_posts/q.md) ![i](_i.png) ![j](x_i.png)\n",
                "_posts/p.md": "p",
                "x_posts/q.md": "q",
                "_i.png": b"1",
                "x_i.png": b"2",
            },
        )
        plan = build_plan(["a.md"], follow=True, cwd=str(repo))
        assert outputs(plan) == {
            "a.md": "a.html",
            "_posts/p.md": "x_posts-2/p.html",
            "x_posts/q.md": "x_posts/q.html",
            "_i.png": "x_i-2.png",
            "x_i.png": "x_i.png",
        }

    def test_a_source_merlin_assets_directory_at_the_root_is_renamed(self, repo):
        write(
            repo,
            {"a.md": "![l](merlin-assets/logo.png)\n", "merlin-assets/logo.png": b"l"},
        )
        plan = build_plan(["a.md"], cwd=str(repo))
        assert outputs(plan)["merlin-assets/logo.png"] == "merlin-assets-2/logo.png"

    def test_no_output_name_starts_with_a_dot_or_an_underscore(self, repo):
        write(
            repo,
            {
                "a.md": "[1](.a/_b/.c.md) ![2](_x/.y/_z.png) [3](.hidden.md)\n",
                ".a/_b/.c.md": "c",
                "_x/.y/_z.png": b"z",
                ".hidden.md": "h",
            },
        )
        plan = build_plan(
            ["a.md"],
            follow=True,
            include=[".a/_b/.c.md", "_x/.y/_z.png", ".hidden.md"],
            cwd=str(repo),
        )
        assert len(plan.files) == 4
        for f in plan.files:
            for segment in f.output.split("/"):
                assert not segment.startswith((".", "_")), f.output

    def test_a_forced_include_outside_pushes_the_site_root_up(self, repo, tmp_path):
        write(repo, {"docs/a.md": "a"})
        write(tmp_path, {"shared/x.csv": "x"})
        plan = build_plan(["docs/a.md"], include=["../shared/x.csv"], cwd=str(repo))
        assert plan.site_root == str(tmp_path.resolve())
        assert outputs(plan) == {
            "repo/docs/a.md": "repo/docs/a.html",
            "shared/x.csv": "shared/x.csv",
        }


# ---------------------------------------------------------------------------
# Golden: the JSON interface and the text tree
# ---------------------------------------------------------------------------


@pytest.fixture
def example(repo, tmp_path):
    """The example of requirements.md, decisions 20 and 21."""
    write(
        repo,
        {
            "docs/architecture.md": "# Architecture\n\n![flux](img/flux.png)\n\n[jobs](jobs.md)\n\n[readme](../../README.md)\n\n[code](../main.py)\n",
            "docs/img/flux.png": b"p" * 86016,
            "docs/jobs.md": "# Jobs\n\n[retention](dev/retention.md)\n",
            "docs/dev/retention.md": "# Retention\n",
            "main.py": "print()\n",
        },
    )
    write(tmp_path, {"README.md": "r"})
    return build_plan(["docs/architecture.md"], follow=True, cwd=str(repo))


def test_the_json_plan_is_pinned(example, repo, tmp_path):
    root = str(repo.resolve())
    sizes = {
        p: (repo / p).stat().st_size
        for p in ("docs/architecture.md", "docs/jobs.md", "docs/dev/retention.md")
    }
    total = (
        sizes["docs/architecture.md"]
        + 86016
        + sizes["docs/jobs.md"]
        + sizes["docs/dev/retention.md"]
    )
    expected = {
        "version": 1,
        "entry": "docs/architecture.md",
        "boundary": {"kind": "git", "root": root},
        "files": [
            {
                "path": "docs/architecture.md",
                "source": f"{root}/docs/architecture.md",
                "output": "architecture.html",
                "kind": "entry",
                "bytes": sizes["docs/architecture.md"],
                "via": None,
            },
            {
                "path": "docs/img/flux.png",
                "source": f"{root}/docs/img/flux.png",
                "output": "img/flux.png",
                "kind": "image",
                "bytes": 86016,
                "via": "docs/architecture.md",
            },
            {
                "path": "docs/jobs.md",
                "source": f"{root}/docs/jobs.md",
                "output": "jobs.html",
                "kind": "link",
                "bytes": sizes["docs/jobs.md"],
                "via": "docs/architecture.md",
            },
            {
                "path": "docs/dev/retention.md",
                "source": f"{root}/docs/dev/retention.md",
                "output": "dev/retention.html",
                "kind": "link",
                "bytes": sizes["docs/dev/retention.md"],
                "via": "docs/jobs.md",
            },
        ],
        "cut": [
            {
                "target": "../../README.md",
                "resolved": str((tmp_path / "README.md").resolve()),
                "from": "docs/architecture.md",
                "kind": "link",
                "reason": "outside_repository",
            },
            {
                "target": "../main.py",
                "resolved": f"{root}/main.py",
                "from": "docs/architecture.md",
                "kind": "link",
                "reason": "not_markdown",
            },
        ],
        "totals": {
            "files": 4,
            "bytes": total,
            "cut": 2,
            "renderer_bytes": RENDERER,
            "site_bytes": total + RENDERER,
        },
        "out": None,
    }
    data = example.to_json()
    assert data == expected
    # The order of the keys is part of the interface.
    assert json.dumps(data) == json.dumps(expected)


def test_the_text_tree_is_pinned(example):
    assert example.to_text() == (
        "docs/architecture.md         102 B   entry\n"
        "├─ docs/img/flux.png         84 KB   image\n"
        "├─ docs/jobs.md               38 B   link\n"
        "│  └─ docs/dev/retention.md   12 B   link (via jobs.md)\n"
        "├─ ../../README.md                   cut: outside the repository (--include to add it)\n"
        "└─ ../main.py                        cut: not a markdown file (--include to add it)\n"
        "4 files, 84 KB · 2 links cut · renderer 210 KB"
    )


def test_the_text_tree_shows_includes_hints_and_mermaid(repo):
    write(
        repo,
        {
            "a.md": "[b](b.md) ![d](d.mmd) [gone](gone.md)\n",
            "b.md": "b",
            "d.mmd": "graph",
            "c.md": "c",
            "notes.txt": "n",
        },
    )
    text = build_plan(["a.md", "c.md"], include=["notes.txt"], cwd=str(repo)).to_text()
    assert text.splitlines() == [
        "a.md        38 B   entry",
        "├─ d.mmd     5 B   image",
        "├─ b.md            cut: not followed (--follow)",
        "└─ gone.md         cut: missing",
        "c.md         1 B   argument",
        "notes.txt    1 B   include",
        "4 files, 45 B · 2 links cut · renderer 210 KB (mermaid +2.8 MB)",
    ]


def test_a_target_cut_from_two_documents_counts_once(repo):
    write(
        repo,
        {
            "a.md": "[x](x.py)\n",
            "b.md": "[x](x.py) [y](y.py)\n",
            "x.py": "x",
            "y.py": "y",
        },
    )
    plan = build_plan(["a.md", "b.md"], cwd=str(repo))
    assert [(c.from_, c.target) for c in plan.cut] == [
        ("a.md", "x.py"),
        ("b.md", "x.py"),
        ("b.md", "y.py"),
    ]
    assert plan.to_json()["totals"]["cut"] == 2


def test_the_mermaid_renderer_counts_only_when_needed(repo):
    write(repo, {"a.md": "a", "m.md": "```mermaid\ngraph\n```\n"})
    assert (
        build_plan(["a.md"], cwd=str(repo)).to_json()["totals"]["renderer_bytes"]
        == RENDERER
    )
    assert (
        build_plan(["m.md"], cwd=str(repo)).to_json()["totals"]["renderer_bytes"]
        == RENDERER + MERMAID
    )


def test_the_renderer_assets_exist_and_carry_no_nerd_font():
    for mermaid in (False, True):
        listed = assets.renderer_assets(mermaid)
        for name, source in listed:
            assert source.is_file(), source
            assert "Nerd" not in name
        assert ("mermaid.min.js" in [n for n, _ in listed]) is mermaid
    fonts = [n for n, _ in assets.renderer_assets(False) if n.startswith("fonts/")]
    assert sorted(fonts) == [
        "fonts/Geist-latin-ext.woff2",
        "fonts/Geist-latin.woff2",
        "fonts/GeistMono-latin-ext.woff2",
        "fonts/GeistMono-latin.woff2",
    ]


def test_the_text_tree_renders_a_chain_deeper_than_the_recursion_limit():
    import sys

    from export.plan import Plan, PlanFile

    depth = sys.getrecursionlimit() + 500
    files = []
    for i in range(depth):
        f = PlanFile(
            path=f"d{i}.md",
            source=f"/r/d{i}.md",
            kind="entry" if i == 0 else "link",
            bytes=1,
            via=None if i == 0 else f"d{i - 1}.md",
        )
        f.body = ""
        files.append(f)
    plan = Plan("d0.md", "git", "/r", files, [], "/r", False)
    lines = plan.to_text().splitlines()
    assert len(lines) == depth + 1
    assert lines[0].startswith("d0.md")
    assert lines[1].startswith("└─ d1.md")
    assert lines[-2].lstrip(" ").startswith(f"└─ d{depth - 1}.md")
    assert lines[-1].startswith(f"{depth} files")
