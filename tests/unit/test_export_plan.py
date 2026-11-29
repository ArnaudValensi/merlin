"""The walk and the plan of `merlin export md` (export/plan.py).

Every test builds its own repository with `git init` in tmp_path: no network,
nothing outside the temp directory.
"""

import os
import subprocess
from pathlib import Path

import pytest

from export.plan import UsageError, build_plan, human_size


def git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
        },
    )


def write(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    return root


def plan_of(root: Path, *docs: str, **kw):
    return build_plan(list(docs), cwd=str(root), **kw)


def files_of(plan) -> list[tuple[str, str, str | None]]:
    return [(f.path, f.kind, f.via) for f in plan.files]


def cuts_of(plan) -> list[tuple[str, str, str]]:
    return [(c.target, c.from_, c.reason) for c in plan.cut]


# ---------------------------------------------------------------------------
# Documents and the default walk
# ---------------------------------------------------------------------------


class TestDefaultWalk:
    def test_images_go_links_are_cut_with_their_reason(self, repo):
        write(
            repo,
            {
                "docs/a.md": "# A\n\n![flow](img/flow.png)\n\n[b](b.md) [code](../main.py)\n",
                "docs/img/flow.png": b"png",
                "docs/b.md": "# B\n",
                "main.py": "print()\n",
            },
        )
        plan = plan_of(repo, "docs/a.md")
        assert files_of(plan) == [
            ("docs/a.md", "entry", None),
            ("docs/img/flow.png", "image", "docs/a.md"),
        ]
        assert cuts_of(plan) == [
            ("b.md", "docs/a.md", "not_followed"),
            ("../main.py", "docs/a.md", "not_markdown"),
        ]
        assert plan.boundary_kind == "git"
        assert plan.boundary_root == str(repo.resolve())

    def test_a_target_cut_twice_in_a_document_is_listed_once_per_document(self, repo):
        write(
            repo,
            {
                "a.md": "[b](b.md) [c](c.py) [again](./b.md#x) [gone](no.md)\n\n"
                "[b again](b.md) ![gone](no.md) [d](d.md)\n",
                "d.md": "[b](b.md) [b](b.md)\n",
                "b.md": "b",
                "c.py": "c",
            },
        )
        plan = plan_of(repo, "a.md", "d.md")
        # The first written form stays; the other document keeps its own entry.
        assert cuts_of(plan) == [
            ("b.md", "a.md", "not_followed"),
            ("c.py", "a.md", "not_markdown"),
            ("no.md", "a.md", "missing"),
            ("b.md", "d.md", "not_followed"),
        ]
        assert plan.to_json()["totals"]["cut"] == 3
        assert plan.to_text().count("cut: not followed") == 2

    def test_a_document_given_twice_counts_once(self, repo):
        write(repo, {"a.md": "x", "b.md": "y"})
        plan = plan_of(repo, "a.md", "b.md", "./a.md", str(repo / "b.md"))
        assert files_of(plan) == [("a.md", "entry", None), ("b.md", "document", None)]

    def test_command_line_documents_are_pages_and_their_links_are_not_cut(self, repo):
        write(
            repo,
            {"a.md": "[b](b.md)\n", "b.md": "[a](a.md) ![i](i.png)\n", "i.png": b"i"},
        )
        plan = plan_of(repo, "a.md", "b.md")
        assert files_of(plan) == [
            ("a.md", "entry", None),
            ("b.md", "document", None),
            ("i.png", "image", "b.md"),
        ]
        assert plan.cut == []

    def test_links_kept_unchanged_are_not_listed(self, repo):
        write(
            repo,
            {
                "a.md": (
                    "[w](https://x.org/a.md) [h](http://x.org) [m](mailto:a@b.c) [s](#sec)\n\n"
                    "![r](https://x.org/i.png) ![d](data:image/png;base64,AAAA)\n"
                ),
            },
        )
        plan = plan_of(repo, "a.md")
        assert files_of(plan) == [("a.md", "entry", None)]
        assert plan.cut == []

    def test_other_schemes_are_unsupported_links(self, repo):
        write(
            repo,
            {
                "a.md": (
                    "[j](javascript:alert(1)) [f](file:///etc/passwd) [p](//host/x.md)\n\n"
                    '![d](data:text/html,x) <a href="vbscript:x">v</a>\n'
                ),
            },
        )
        plan = plan_of(repo, "a.md")
        reasons = [(c.target, c.kind, c.reason, c.resolved) for c in plan.cut]
        assert reasons == [
            ("javascript:alert(1)", "link", "unsupported_link", None),
            ("file:///etc/passwd", "link", "unsupported_link", None),
            ("//host/x.md", "link", "unsupported_link", None),
            ("vbscript:x", "link", "unsupported_link", None),
        ]

    def test_missing_and_directory_targets(self, repo):
        write(
            repo, {"a.md": "[gone](gone.md) ![no](no.png) [d](sub)\n", "sub/x.txt": "x"}
        )
        plan = plan_of(repo, "a.md")
        assert [(c.target, c.kind, c.reason) for c in plan.cut] == [
            ("gone.md", "link", "missing"),
            ("no.png", "image", "missing"),
            ("sub", "link", "directory"),
        ]
        assert plan.cut[0].resolved == str(repo.resolve() / "gone.md")

    def test_an_image_also_linked_is_not_cut(self, repo):
        write(
            repo, {"a.md": "[![x](a.png)](a.png) and [again](a.png)\n", "a.png": b"p"}
        )
        plan = plan_of(repo, "a.md")
        assert files_of(plan) == [("a.md", "entry", None), ("a.png", "image", "a.md")]
        assert plan.cut == []

    def test_query_is_dropped_and_fragment_does_not_change_the_target(self, repo):
        write(
            repo,
            {
                "a.md": "[b](b.md?x=1#part) ![i](i.png?v=2)\n",
                "b.md": "b",
                "i.png": b"i",
            },
        )
        plan = plan_of(repo, "a.md", follow=True)
        assert files_of(plan) == [
            ("a.md", "entry", None),
            ("b.md", "link", "a.md"),
            ("i.png", "image", "a.md"),
        ]

    def test_percent_encoded_and_angle_bracket_targets(self, repo):
        write(
            repo,
            {
                "a.md": "[s](my%20doc.md) [u](<other doc.md>) ![p](d%C3%A9j%C3%A0.png) [c](100%.md)\n",
                "my doc.md": "1",
                "other doc.md": "2",
                "déjà.png": b"3",
                "100%.md": "4",
            },
        )
        plan = plan_of(repo, "a.md", follow=True)
        assert [f.path for f in plan.files] == [
            "a.md",
            "my doc.md",
            "other doc.md",
            "déjà.png",
            "100%.md",
        ]

    def test_markdown_extension_is_case_insensitive(self, repo):
        write(repo, {"A.MD": "[b](b.Markdown)\n", "b.Markdown": "b"})
        plan = plan_of(repo, "A.MD", follow=True)
        assert [f.kind for f in plan.files] == ["entry", "link"]


# ---------------------------------------------------------------------------
# Extraction: a real parser
# ---------------------------------------------------------------------------


class TestExtraction:
    def test_reference_links_and_autolinks(self, repo):
        write(
            repo,
            {
                "a.md": "See [the guide][g] and ![logo][l] and <https://x.org>.\n\n[g]: g.md\n[l]: logo.png\n",
                "g.md": "g",
                "logo.png": b"l",
            },
        )
        plan = plan_of(repo, "a.md")
        assert files_of(plan) == [
            ("a.md", "entry", None),
            ("logo.png", "image", "a.md"),
        ]
        assert cuts_of(plan) == [("g.md", "a.md", "not_followed")]

    def test_links_in_code_are_not_links(self, repo):
        write(
            repo,
            {
                "a.md": "`[x](x.md)`\n\n```\n[y](y.md) ![z](z.png)\n```\n\n    [w](w.md)\n",
                "x.md": "x",
                "y.md": "y",
                "z.png": b"z",
                "w.md": "w",
            },
        )
        plan = plan_of(repo, "a.md", follow=True)
        assert files_of(plan) == [("a.md", "entry", None)]
        assert plan.cut == []

    def test_raw_html_src_and_href_in_both_quotes(self, repo):
        write(
            repo,
            {
                "a.md": (
                    '<div>\n<img src=\'one.png\' alt="x">\n<a href="b.md">b</a>\n</div>\n\n'
                    "Inline <img src=\"two.png\"> and <a href='c.txt'>c</a>.\n"
                ),
                "one.png": b"1",
                "two.png": b"2",
                "b.md": "b",
                "c.txt": "c",
            },
        )
        plan = plan_of(repo, "a.md", follow=True)
        assert files_of(plan) == [
            ("a.md", "entry", None),
            ("one.png", "image", "a.md"),
            ("b.md", "link", "a.md"),
            ("two.png", "image", "a.md"),
        ]
        assert cuts_of(plan) == [("c.txt", "a.md", "not_markdown")]

    def test_mermaid_fence_and_mmd_image_need_mermaid(self, repo):
        write(
            repo,
            {
                "a.md": "# A\n",
                "f.md": "```mermaid\ngraph LR\n```\n",
                "m.md": "![d](d.mmd)\n",
                "d.mmd": "graph",
            },
        )
        assert plan_of(repo, "a.md").mermaid is False
        assert plan_of(repo, "f.md").mermaid is True
        plan = plan_of(repo, "m.md")
        assert plan.mermaid is True
        assert files_of(plan)[1] == ("d.mmd", "image", "m.md")

    def test_mmd_used_as_a_link_is_not_a_markdown_file(self, repo):
        write(repo, {"a.md": "[d](d.mmd)\n", "d.mmd": "graph"})
        plan = plan_of(repo, "a.md")
        assert cuts_of(plan) == [("d.mmd", "a.md", "not_markdown")]
        assert plan.mermaid is False


class TestFrontmatter:
    def test_frontmatter_is_removed_and_its_links_ignored(self, repo):
        write(
            repo,
            {
                "a.md": "---\ntitle: The Title\nsee: '[x](x.md)'\n---\n# Heading\n\n![i](i.png)\n",
                "i.png": b"i",
                "x.md": "x",
            },
        )
        plan = plan_of(repo, "a.md")
        page = plan.files[0]
        assert page.body == "# Heading\n\n![i](i.png)\n"
        assert page.title == "The Title"
        assert files_of(plan) == [("a.md", "entry", None), ("i.png", "image", "a.md")]
        assert plan.cut == []

    def test_title_falls_back_to_the_first_h1_then_the_file_name(self, repo):
        write(
            repo,
            {
                "a.md": "Intro\n\n# First *Heading* `x`\n\n# Second\n",
                "b.md": "## Only h2\n",
            },
        )
        assert plan_of(repo, "a.md").files[0].title == "First Heading x"
        assert plan_of(repo, "b.md").files[0].title == "b.md"

    def test_a_frontmatter_that_does_not_parse_stays(self, repo):
        content = "---\n: : bad [\n---\nBody\n"
        write(repo, {"a.md": content})
        assert plan_of(repo, "a.md").files[0].body == content


# ---------------------------------------------------------------------------
# --follow, --exclude, --include
# ---------------------------------------------------------------------------


class TestFollow:
    def test_follow_is_transitive_breadth_first_and_survives_cycles(self, repo):
        write(
            repo,
            {
                "a.md": "[b](b.md) [c](c.md)\n",
                "b.md": "[d](sub/d.md) [a](a.md)\n",
                "c.md": "[a](a.md) ![i](i.png)\n",
                "sub/d.md": "[b](../b.md) [a](/a.md)\n",
                "i.png": b"i",
            },
        )
        plan = plan_of(repo, "a.md", follow=True)
        assert files_of(plan) == [
            ("a.md", "entry", None),
            ("b.md", "link", "a.md"),
            ("c.md", "link", "a.md"),
            ("sub/d.md", "link", "b.md"),
            ("i.png", "image", "c.md"),
        ]
        assert cuts_of(plan) == [("/a.md", "sub/d.md", "missing")]


class TestExclude:
    def test_exclude_a_file_and_what_only_it_reaches(self, repo):
        write(
            repo,
            {
                "a.md": "[b](b.md) [c](c.md)\n",
                "b.md": "![only](only-b.png) [d](d.md)\n",
                "c.md": "[d](d.md)\n",
                "d.md": "d",
                "only-b.png": b"o",
            },
        )
        plan = plan_of(repo, "a.md", follow=True, exclude=["b.md"])
        assert [f.path for f in plan.files] == ["a.md", "c.md", "d.md"]
        assert cuts_of(plan) == [("b.md", "a.md", "excluded")]

    def test_exclude_a_directory_excludes_everything_under_it(self, repo):
        write(
            repo,
            {
                "a.md": "[x](drafts/x.md) ![i](drafts/img/i.png) [y](drafts/deep/y.md)\n",
                "drafts/x.md": "x",
                "drafts/img/i.png": b"i",
                "drafts/deep/y.md": "y",
            },
        )
        plan = plan_of(repo, "a.md", follow=True, exclude=["drafts"])
        assert [f.path for f in plan.files] == ["a.md"]
        assert [c.reason for c in plan.cut] == ["excluded"] * 3

    def test_exclude_paths_resolve_against_the_current_directory(self, repo):
        write(repo, {"docs/a.md": "[b](b.md)\n", "docs/b.md": "b"})
        plan = build_plan(
            ["a.md"], follow=True, exclude=["b.md"], cwd=str(repo / "docs")
        )
        assert [f.path for f in plan.files] == ["docs/a.md"]


class TestInclude:
    def test_include_lifts_not_markdown_and_not_followed(self, repo):
        write(
            repo,
            {
                "a.md": "[data](data.csv) [b](b.md)\n",
                "data.csv": "1,2",
                "b.md": "![i](i.png)\n",
                "i.png": b"i",
            },
        )
        plan = plan_of(repo, "a.md", include=["data.csv", "b.md"])
        assert files_of(plan) == [
            ("a.md", "entry", None),
            ("data.csv", "file", "a.md"),
            ("b.md", "document", "a.md"),
            ("i.png", "image", "b.md"),
        ]
        assert plan.cut == []

    def test_include_lifts_git_ignored_and_outside_the_repository(self, repo, tmp_path):
        write(
            repo,
            {
                ".gitignore": "secret.txt\n",
                "a.md": "[s](secret.txt) [o](../outside.txt)\n",
                "secret.txt": "s",
            },
        )
        write(tmp_path, {"outside.txt": "o"})
        plan = plan_of(repo, "a.md")
        assert [c.reason for c in plan.cut] == ["git_ignored", "outside_repository"]
        plan = plan_of(repo, "a.md", include=["secret.txt", "../outside.txt"])
        assert plan.cut == []
        outside = str((tmp_path / "outside.txt").resolve())
        assert [(f.path, f.kind) for f in plan.files] == [
            ("a.md", "entry"),
            ("secret.txt", "file"),
            (outside, "file"),
        ]

    def test_an_unlinked_include_goes_with_no_via_and_is_walked(self, repo):
        write(
            repo,
            {
                "a.md": "a",
                "notes.md": "![n](n.png) [x](x.md)\n",
                "n.png": b"n",
                "x.md": "x",
                "data.bin": b"d",
            },
        )
        plan = plan_of(repo, "a.md", include=["notes.md", "data.bin"])
        assert files_of(plan) == [
            ("a.md", "entry", None),
            ("notes.md", "document", None),
            ("n.png", "image", "notes.md"),
            ("data.bin", "file", None),
        ]
        assert cuts_of(plan) == [("x.md", "notes.md", "not_followed")]
        follow = plan_of(repo, "a.md", include=["notes.md"], follow=True)
        assert ("x.md", "link", "notes.md") in files_of(follow)


# ---------------------------------------------------------------------------
# The boundary
# ---------------------------------------------------------------------------


class TestBoundary:
    def test_outside_the_repository(self, repo, tmp_path):
        write(repo, {"docs/a.md": "[r](../../README.md) ![i](../../i.png)\n"})
        write(tmp_path, {"README.md": "r", "i.png": b"i"})
        plan = plan_of(repo, "docs/a.md", follow=True)
        assert [(c.kind, c.reason) for c in plan.cut] == [
            ("link", "outside_repository"),
            ("image", "outside_repository"),
        ]
        assert plan.cut[0].resolved == str((tmp_path / "README.md").resolve())

    def test_git_ignored_files_are_cut_tracked_ones_are_not(self, repo):
        write(
            repo,
            {
                ".gitignore": "*.log\nprivate/\n.env\n",
                "a.md": "[e](.env) [p](private/p.md) ![l](app.log) ![t](tracked.log) [u](untracked.md)\n",
                ".env": "SECRET=1",
                "private/p.md": "p",
                "app.log": "l",
                "tracked.log": "t",
                "untracked.md": "u",
            },
        )
        git(repo, "add", "-f", "tracked.log")
        plan = plan_of(repo, "a.md", follow=True)
        assert [(c.target, c.reason) for c in plan.cut] == [
            (".env", "git_ignored"),
            ("private/p.md", "git_ignored"),
            ("app.log", "git_ignored"),
        ]
        assert [f.path for f in plan.files] == ["a.md", "tracked.log", "untracked.md"]

    def test_the_git_directory_is_outside_the_repository(self, repo):
        write(
            repo,
            {
                "a.md": "![c](.git/config) [h](.git/HEAD) ![d](sub/.git/x.png)\n",
                "sub/.git/x.png": b"x",
            },
        )
        plan = plan_of(repo, "a.md")
        assert [f.path for f in plan.files] == ["a.md"]
        assert [c.reason for c in plan.cut] == ["outside_repository"] * 3

    def test_the_git_ignore_check_is_one_batch_per_document(self, repo, monkeypatch):
        write(
            repo,
            {".gitignore": "x*\n", "a.md": "![1](x1.png) ![2](x2.png) ![3](y.png)\n"},
        )
        write(repo, {"x1.png": b"1", "x2.png": b"2", "y.png": b"3"})
        calls = []
        real_run = subprocess.run

        def spy(cmd, *a, **kw):
            if "check-ignore" in cmd:
                calls.append(kw.get("input"))
                assert "--no-index" not in cmd
            return real_run(cmd, *a, **kw)

        monkeypatch.setattr("export.plan.subprocess.run", spy)
        plan = plan_of(repo, "a.md")
        assert len(calls) == 1
        assert sorted(calls[0].split("\0")) == ["", "x1.png", "x2.png", "y.png"]
        assert [f.path for f in plan.files] == ["a.md", "y.png"]

    def test_a_symlink_leaving_the_repository_is_outside(self, repo, tmp_path):
        write(
            tmp_path,
            {
                "elsewhere/secret.md": "s",
                "elsewhere/other.md": "o",
                "elsewhere/s.png": b"s",
            },
        )
        write(repo, {"a.md": "[l](link.md) ![i](img.png) [d](dir/other.md)\n"})
        (repo / "link.md").symlink_to(tmp_path / "elsewhere/secret.md")
        (repo / "img.png").symlink_to(tmp_path / "elsewhere/s.png")
        (repo / "dir").symlink_to(tmp_path / "elsewhere")
        plan = plan_of(repo, "a.md", follow=True)
        assert [c.reason for c in plan.cut] == ["outside_repository"] * 3
        assert [f.path for f in plan.files] == ["a.md"]

    def test_a_symlink_inside_the_repository_is_one_file(self, repo):
        write(repo, {"a.md": "![1](real.png) ![2](alias.png)\n", "real.png": b"r"})
        (repo / "alias.png").symlink_to(repo / "real.png")
        plan = plan_of(repo, "a.md")
        assert [f.path for f in plan.files] == ["a.md", "real.png"]

    def test_a_submodule_or_nested_repository_is_another_repository(self, repo):
        write(
            repo, {"a.md": "[n](nested/docs/x.md) ![i](nested/i.png) [s](sub/y.md)\n"}
        )
        nested = repo / "nested"
        nested.mkdir()
        git(nested, "init", "-q")
        write(nested, {"docs/x.md": "x", "i.png": b"i"})
        # A submodule's checkout carries a .git file, not a directory.
        write(repo, {"sub/.git": "gitdir: ../.git/modules/sub\n", "sub/y.md": "y"})
        plan = plan_of(repo, "a.md", follow=True)
        assert [c.reason for c in plan.cut] == ["outside_repository"] * 3
        assert [f.path for f in plan.files] == ["a.md"]

    def test_an_entry_inside_a_nested_repository_has_that_repository_as_boundary(
        self, repo
    ):
        nested = repo / "nested"
        nested.mkdir()
        git(nested, "init", "-q")
        write(nested, {"a.md": "[up](../top.md)\n"})
        write(repo, {"top.md": "t"})
        plan = plan_of(nested, "a.md", follow=True)
        assert plan.boundary_root == str(nested.resolve())
        assert [c.reason for c in plan.cut] == ["outside_repository"]

    def test_absolute_and_home_links_face_the_same_boundary(
        self, repo, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("HOME", str(tmp_path))
        write(tmp_path, {"other.md": "o"})
        write(
            repo,
            {
                "docs/a.md": f"[abs]({repo}/docs/b.md) [home](~/repo/c.md) [out](~/other.md) ![i]({repo}/i.png)\n",
                "docs/b.md": "b",
                "c.md": "c",
                "i.png": b"i",
            },
        )
        plan = plan_of(repo, "docs/a.md", follow=True)
        assert files_of(plan) == [
            ("docs/a.md", "entry", None),
            ("docs/b.md", "link", "docs/a.md"),
            ("c.md", "link", "docs/a.md"),
            ("i.png", "image", "docs/a.md"),
        ]
        assert cuts_of(plan) == [("~/other.md", "docs/a.md", "outside_repository")]
        page = plan.files[0]
        assert page.aliases == {
            f"{repo}/docs/b.md": "docs/b.md",
            "~/repo/c.md": "c.md",
            f"{repo}/i.png": "i.png",
        }

    def test_an_entry_outside_any_repository_is_bounded_by_its_directory(
        self, tmp_path
    ):
        root = tmp_path / "scratch"
        write(
            root,
            {
                "a.md": "[b](sub/b.md) [up](../up.md) [ig](.env)\n",
                "sub/b.md": "b",
                ".env": "not checked by git",
            },
        )
        write(tmp_path, {"up.md": "u", ".gitignore": ".env\n"})
        plan = plan_of(root, "a.md", follow=True)
        assert plan.boundary_kind == "directory"
        assert plan.boundary_root == str(root.resolve())
        assert [f.path for f in plan.files] == ["a.md", "sub/b.md"]
        assert cuts_of(plan) == [
            ("../up.md", "a.md", "outside_directory"),
            (".env", "a.md", "not_markdown"),
        ]

    def test_command_line_documents_go_even_outside_but_the_boundary_stays_the_entrys(
        self, repo, tmp_path
    ):
        write(
            tmp_path,
            {
                "far/b.md": "[n](near.md) ![i](i.png)\n",
                "far/near.md": "n",
                "far/i.png": b"i",
            },
        )
        write(repo, {"a.md": "a"})
        far = str((tmp_path / "far/b.md").resolve())
        plan = plan_of(repo, "a.md", far, follow=True)
        assert files_of(plan) == [("a.md", "entry", None), (far, "document", None)]
        assert [(c.target, c.reason) for c in plan.cut] == [
            ("near.md", "outside_repository"),
            ("i.png", "outside_repository"),
        ]


# ---------------------------------------------------------------------------
# Usage errors raised by the library
# ---------------------------------------------------------------------------


class TestUsageErrors:
    @pytest.mark.parametrize(
        "docs, kw, message",
        [
            (["gone.md"], {}, "document not found: gone.md"),
            (["sub"], {}, "a directory, not a markdown document: sub"),
            (["x.txt"], {}, "not a markdown document (.md or .markdown): x.txt"),
            (["a.md"], {"include": ["nope.csv"]}, "--include not found: nope.csv"),
            (
                ["a.md"],
                {"include": ["sub"]},
                "--include takes a file, not a directory: sub",
            ),
            (
                ["a.md"],
                {"include": ["x.txt"], "exclude": ["./x.txt"]},
                "excluded: ./x.txt",
            ),
            (["a.md"], {"exclude": ["a.md"]}, "excluded: a.md"),
        ],
    )
    def test_bad_arguments(self, repo, docs, kw, message):
        write(repo, {"a.md": "a", "x.txt": "x", "sub/k": "k"})
        with pytest.raises(UsageError, match=None) as exc:
            plan_of(repo, *docs, **kw)
        assert message in str(exc.value)

    def test_an_excluded_directory_does_not_remove_an_explicit_file(self, repo):
        write(
            repo, {"docs/a.md": "![i](i.png)\n", "docs/i.png": b"i", "docs/x.csv": "x"}
        )
        plan = plan_of(repo, "docs/a.md", exclude=["docs"], include=["docs/x.csv"])
        assert [f.path for f in plan.files] == ["docs/a.md", "docs/x.csv"]
        assert cuts_of(plan) == [("i.png", "docs/a.md", "excluded")]


def test_human_sizes():
    assert human_size(0) == "0 B"
    assert human_size(1023) == "1023 B"
    assert human_size(12288) == "12 KB"
    assert human_size(86016) == "84 KB"
    assert human_size(int(2.8 * 1024 * 1024)) == "2.8 MB"


# ---------------------------------------------------------------------------
# Review round of phase 2: what the browser renders, not what a regex sees
# ---------------------------------------------------------------------------


class TestRenderedReferencesOnly:
    def test_raw_html_is_parsed_like_a_browser(self, repo):
        write(
            repo,
            {
                "a.md": (
                    '<img alt="a > b" src="photo.png">\n\n'
                    "<div title='src=\"secret.toml\"'>Example</div>\n\n"
                    '<!-- <img src="commented.png"> -->\n\n'
                    "<script>var s = '<img src=\"scripted.png\">';</script>\n\n"
                    'Inline <span data-x=\'href="x.md"\'>t</span> and <img src="inline.png" alt="1 > 0">.\n'
                ),
                "photo.png": b"p",
                "secret.toml": "s",
                "commented.png": b"c",
                "scripted.png": b"s",
                "x.md": "x",
                "inline.png": b"i",
            },
        )
        plan = plan_of(repo, "a.md", follow=True)
        assert [f.path for f in plan.files] == ["a.md", "photo.png", "inline.png"]
        assert plan.cut == []

    def test_inline_script_and_style_text_is_not_html(self, repo):
        write(
            repo,
            {
                "a.md": (
                    "Text <script>const s = '<img src=\"s.png\">';</script> after ![real](r.png)\n\n"
                    'Text <style>/* <img src="t.png"> */</style> after <img src="r2.png">\n'
                ),
                "s.png": b"s",
                "t.png": b"t",
                "r.png": b"r",
                "r2.png": b"r",
            },
        )
        plan = plan_of(repo, "a.md")
        assert [f.path for f in plan.files] == ["a.md", "r.png", "r2.png"]
        assert plan.cut == []

    def test_markdown_inside_an_open_script_renders_as_its_text(self, repo):
        write(
            repo,
            {
                "a.md": (
                    "Start <script>\n\n![inside](in.png) [l](l.md)\n\nmore</script> done ![out](out.png)\n\n"
                    '<textarea>![t](ta.png) <img src="ta2.png"></textarea>\n\n'
                    'Title <title><img src="ti.png"></title> [after](after.md)\n'
                ),
                "in.png": b"i",
                "l.md": "l",
                "out.png": b"o",
                "ta.png": b"t",
                "ta2.png": b"t",
                "ti.png": b"t",
                "after.md": "a",
            },
        )
        plan = plan_of(repo, "a.md", follow=True)
        assert [f.path for f in plan.files] == ["a.md", "out.png", "after.md"]
        assert plan.cut == []

    def test_an_image_alt_text_is_not_walked(self, repo):
        write(
            repo,
            {
                "a.md": "![![inner](secret.toml) and [l](l.md)](d.mmd)\n",
                "d.mmd": "graph",
                "secret.toml": "s",
                "l.md": "l",
            },
        )
        plan = plan_of(repo, "a.md", follow=True)
        assert [f.path for f in plan.files] == ["a.md", "d.mmd"]
        assert plan.cut == []


class TestMermaidNeed:
    @pytest.mark.parametrize(
        "body",
        ["[source](d.mmd) ![diagram](d.mmd)\n", "![diagram](d.mmd) [source](d.mmd)\n"],
    )
    def test_an_mmd_image_needs_mermaid_whatever_reached_it_first(self, repo, body):
        write(repo, {"a.md": body, "d.mmd": "graph"})
        plan = plan_of(repo, "a.md", include=["d.mmd"])
        assert plan.mermaid is True
        assert plan.files[0].mermaid is True
        assert "mermaid.min.js" in [name for name, _src in plan.renderer]

    def test_an_mmd_first_linked_by_an_earlier_page_then_used_as_an_image(self, repo):
        write(
            repo,
            {
                "a.md": "[s](d.mmd) [b](b.md)\n",
                "b.md": "![diagram](d.mmd)\n",
                "d.mmd": "graph",
            },
        )
        plan = plan_of(repo, "a.md", follow=True, include=["d.mmd"])
        assert [(f.path, f.kind) for f in plan.files] == [
            ("a.md", "entry"),
            ("d.mmd", "file"),
            ("b.md", "link"),
        ]
        assert [f.mermaid for f in plan.files if f.page] == [False, True]
        assert plan.mermaid is True

    def test_an_mmd_only_linked_does_not_need_mermaid(self, repo):
        write(repo, {"a.md": "[source](d.mmd)\n", "d.mmd": "graph"})
        plan = plan_of(repo, "a.md", include=["d.mmd"])
        assert plan.mermaid is False
        assert "mermaid.min.js" not in [name for name, _src in plan.renderer]


@pytest.mark.parametrize(
    "body",
    [
        'A <SCRIPT>x <img src="in.png"></Script > ![o](out.png)',
        'A <script/> <img src="in.png"></script> <img src="out.png">',
        'A <!-- <script> --> <img src="out.png">',
        '<div>\n<style>\n<img src="in.png">\n</style>\n<img src="out.png">\n</div>',
        'A <scripts> <img src="out.png">',
    ],
)
def test_raw_text_ends_where_a_browser_ends_it(body):
    from export.plan import extract

    assert [ref.raw for ref in extract(body)[0]] == ["out.png"]


def test_a_raw_text_element_keeps_its_own_src():
    from export.plan import extract

    body = '<iframe src="frame.html"><img src="in.png"></iframe>\n\n![o](out.png)'
    assert [(r.kind, r.raw) for r in extract(body)[0]] == [
        ("image", "frame.html"),
        ("image", "out.png"),
    ]
