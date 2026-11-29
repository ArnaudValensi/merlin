"""`merlin export md`: the parser, the usage errors and the exit codes
(export/cli.py), and its delegation from cli.py."""

import json

import pytest

from cli import cli_main
from export import assets
from export.cli import main
from tests.unit.test_export_plan import git, write


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    write(
        root,
        {
            "a.md": "# A\n\n![i](i.png) [b](b.md) [c](c.py)\n",
            "i.png": b"i",
            "b.md": "b",
            "c.py": "c",
            "sub/k": "k",
        },
    )
    monkeypatch.chdir(root)
    monkeypatch.setattr(assets, "asset_bytes", lambda mermaid: 215040)
    return root


def run(capsys, *argv):
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


class TestPlan:
    def test_plan_prints_the_tree_and_writes_nothing(self, repo, capsys, tmp_path):
        before = sorted(p.name for p in tmp_path.rglob("*"))
        code, out, err = run(capsys, "md", "a.md", "--plan")
        assert code == 0 and err == ""
        assert out.splitlines()[0].startswith("a.md")
        assert "cut: not followed (--follow)" in out
        assert "cut: not a markdown file (--include to add it)" in out
        assert out.splitlines()[-1] == "2 files, 38 B · 2 links cut · renderer 210 KB"
        assert sorted(p.name for p in tmp_path.rglob("*")) == before

    def test_json_prints_the_plan_with_or_without_plan(self, repo, capsys):
        code, out, _ = run(capsys, "md", "a.md", "--plan", "--json", "--follow")
        assert code == 0
        data = json.loads(out)
        assert list(data) == [
            "version",
            "entry",
            "boundary",
            "files",
            "cut",
            "totals",
            "out",
        ]
        assert data["version"] == 1 and data["out"] is None
        assert [f["path"] for f in data["files"]] == ["a.md", "i.png", "b.md"]
        assert [c["reason"] for c in data["cut"]] == ["not_markdown"]

    def test_include_and_exclude_reach_the_walk(self, repo, capsys):
        code, out, _ = run(
            capsys,
            "md",
            "a.md",
            "--plan",
            "--json",
            "--follow",
            "--exclude",
            "b.md",
            "--include",
            "c.py",
        )
        data = json.loads(out)
        assert [f["path"] for f in data["files"]] == ["a.md", "i.png", "c.py"]
        assert [(c["target"], c["reason"]) for c in data["cut"]] == [
            ("b.md", "excluded")
        ]


class TestUsageErrors:
    @pytest.mark.parametrize(
        "argv, message",
        [
            (
                ["md", "a.md"],
                "--out is required to write the site, or --plan to preview it",
            ),
            (["md", "gone.md", "--plan"], "document not found: gone.md"),
            (["md", "sub", "--plan"], "a directory, not a markdown document: sub"),
            (
                ["md", "c.py", "--plan"],
                "not a markdown document (.md or .markdown): c.py",
            ),
            (
                ["md", "a.md", "--plan", "--include", "sub"],
                "--include takes a file, not a directory: sub",
            ),
            (
                ["md", "a.md", "--plan", "--include", "nope"],
                "--include not found: nope",
            ),
            (
                ["md", "a.md", "--plan", "--include", "c.py", "--exclude", "c.py"],
                "the same path is exported explicitly (a document or --include) and excluded: c.py",
            ),
        ],
    )
    def test_one_line_on_stderr_and_exit_2(self, repo, capsys, argv, message):
        code, out, err = run(capsys, *argv)
        assert code == 2
        assert out == ""
        assert err == f"merlin export md: error: {message}\n"

    def test_a_non_empty_out_is_refused_and_left_alone(self, repo, capsys, tmp_path):
        out_dir = tmp_path / "site"
        write(out_dir, {"keep.txt": "mine"})
        code, out, err = run(capsys, "md", "a.md", "--out", str(out_dir))
        assert code == 2
        assert "--out is not empty" in err
        assert [p.name for p in out_dir.iterdir()] == ["keep.txt"]
        assert (out_dir / "keep.txt").read_text() == "mine"

    def test_an_out_that_is_a_file_is_refused(self, repo, capsys, tmp_path):
        target = tmp_path / "file"
        target.write_text("x")
        code, _out, err = run(capsys, "md", "a.md", "--out", str(target))
        assert code == 2
        assert "--out must be a new or empty directory" in err
        assert target.read_text() == "x"

    def test_argparse_errors_exit_2(self, repo, capsys):
        with pytest.raises(SystemExit) as exc:
            main(["md"])
        assert exc.value.code == 2
        with pytest.raises(SystemExit) as exc:
            main([])
        assert exc.value.code == 2


class TestHelp:
    def test_help_carries_examples(self, capsys):
        with pytest.raises(SystemExit) as exc:
            main(["md", "--help"])
        assert exc.value.code == 0
        out = capsys.readouterr().out
        assert "merlin export md" in out
        assert "Examples:" in out and "--plan --json" in out

    def test_cli_delegates_export(self, repo, capsys):
        with pytest.raises(SystemExit) as exc:
            cli_main(["export", "md", "a.md", "--plan"])
        assert exc.value.code == 0
        assert capsys.readouterr().out.startswith("a.md")
        with pytest.raises(SystemExit) as exc:
            cli_main(["export", "md", "a.md"])
        assert exc.value.code == 2
