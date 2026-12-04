"""Merlin development task runner.

Usage: uv run scripts.py <command>
"""

import argparse
import shutil
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent

# Pin the linters/typechecker so `validate` is reproducible. An unpinned
# `uvx ruff` / `uvx ty` resolves to whatever is latest, and newer releases
# change formatting (e.g. Python blocks inside markdown) or tighten type
# inference, breaking validate on unrelated files. Bump these deliberately.
RUFF = "ruff@0.16.2"
TY = "ty@0.0.69"


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    print(f"  → {' '.join(cmd)}")
    # Plain output whatever shell runs this: Python 3.14's argparse colours its
    # usage when FORCE_COLOR is set (some tool shells export it), and tests
    # that read that text would then differ between two terminals.
    env = {k: v for k, v in os.environ.items() if k != "FORCE_COLOR"}
    env["PYTHON_COLORS"] = "0"
    return subprocess.run(cmd, cwd=ROOT, env=env)


def run_js_tests() -> int:
    """Run the browser-side unit tests with node's built-in runner (no deps).

    Covers logic that only runs in the browser and so cannot be reached from
    pytest — today the terminal's clipboard ladder (``tests/js/``). node is not
    needed to run Merlin, only to check this, so a machine without it gets a
    notice instead of a failure. node expands the glob itself; no shell needed.
    """
    if shutil.which("node") is None:
        print("  → node not found, skipping JS tests (tests/js/)")
        return 0
    return run(["node", "--test", "tests/js/*.test.js"]).returncode


def cmd_test(args):
    """Run unit and integration tests (~4s)."""
    py = run(["uv", "run", "pytest", "tests/unit/", "-v"])
    sys.exit(max(py.returncode, run_js_tests()))


def cmd_test_e2e(args):
    """Run E2E tests with Playwright (~2min).

    Ensures both Firefox and Chromium are installed first. Firefox covers
    the markdown / project-switcher suites; Chromium with swiftshader covers
    the 3D preview suite (Firefox headless lacks a usable WebGL context on
    most Linux CI images). Playwright's installer is idempotent — already
    present browsers are skipped, so this adds no latency after first run.
    """
    install = run(
        [
            "uv",
            "run",
            "--with",
            "playwright",
            "playwright",
            "install",
            "firefox",
            "chromium",
        ]
    )
    if install.returncode != 0:
        sys.exit(install.returncode)
    sys.exit(
        run(
            ["uv", "run", "--with", "playwright", "pytest", "tests/e2e/", "-v"]
        ).returncode
    )


def cmd_render_icons(args):
    """Render the app icons of every environment color (~1s).

    One recipe from ``env_color.app_icon_svg``: a full-bleed dark plate, no
    border, the favicon's mark in the safe zone, the color's accent. Four PNGs
    per color under ``static/icons/<color>/``, committed, so an instance never
    needs a rasterizer. Needs ``rsvg-convert`` (librsvg) on this machine. Run
    it after a change to the palette or to ``static/favicon.svg``, then commit
    the PNGs. ``tests/unit/test_env_color.py`` checks the sets are complete and
    match this recipe.
    """
    if shutil.which("rsvg-convert") is None:
        print("rsvg-convert not found: install librsvg (pacman -S librsvg)")
        sys.exit(1)
    sys.path.insert(0, str(ROOT))
    import env_color

    favicon = (ROOT / "static" / "favicon.svg").read_text()
    for name, _ in env_color.PALETTE:
        out_dir = ROOT / "static" / "icons" / name
        out_dir.mkdir(parents=True, exist_ok=True)
        svg = env_color.app_icon_svg(favicon, name)
        for file, size in env_color.ICON_FILES:
            result = subprocess.run(
                ["rsvg-convert", "-w", str(size), "-h", str(size)],
                input=svg.encode(),
                capture_output=True,
                cwd=ROOT,
            )
            if result.returncode != 0:
                print(result.stderr.decode())
                sys.exit(result.returncode)
            (out_dir / file).write_bytes(result.stdout)
        print(f"  → static/icons/{name}/ ({len(env_color.ICON_FILES)} files)")


def cmd_vendor_mermaid(args):
    """Vendor mermaid.min.js from npm with Merlin's patch (tools/vendor_mermaid.py)."""
    from tools import vendor_mermaid

    sys.exit(vendor_mermaid.main(args.version))


def cmd_lint(args):
    """Run ruff lint + format check + ty."""
    lint = run(["uvx", RUFF, "check", "."])
    fmt = run(["uvx", RUFF, "format", "--check", "."])
    types = run(["uvx", TY, "check"])
    sys.exit(max(lint.returncode, fmt.returncode, types.returncode))


def cmd_validate(args):
    """Full validation: lint + format + typecheck + tests. Fails fast."""
    for cmd in [
        ["uvx", RUFF, "check", "."],
        ["uvx", RUFF, "format", "--check", "."],
        ["uvx", TY, "check"],
        ["uv", "run", "pytest", "tests/unit/", "-v"],
    ]:
        result = run(cmd)
        if result.returncode != 0:
            sys.exit(result.returncode)

    js = run_js_tests()
    if js != 0:
        sys.exit(js)


def main():
    parser = argparse.ArgumentParser(
        description="Merlin development task runner.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", title="commands")

    sub.add_parser("test", help="Run unit tests (~4s)")
    sub.add_parser("test-e2e", help="Run E2E tests with Playwright (~2min)")
    sub.add_parser(
        "render-icons", help="Render the app icons of every environment color"
    )
    vendor = sub.add_parser(
        "vendor-mermaid",
        help="Download mermaid.min.js from npm, patch it, write static/vendor/",
        description=(
            "Download package/dist/mermaid.min.js of the npm tarball of VERSION,"
            " apply Merlin's one patch (an HTML label wraps within 1px of the"
            " wrapping width), prepend the header comment and write"
            " static/vendor/mermaid.min.js. Refuses, and writes nothing, when the"
            " patch does not match exactly once: the upstream code changed."
            " See docs/dev/markdown-export.md."
        ),
        epilog="example: uv run scripts.py vendor-mermaid 11.13.0",
    )
    vendor.add_argument("version", help="the mermaid version, e.g. 11.13.0")
    sub.add_parser("lint", help="Run ruff lint + format check + pyright")
    sub.add_parser(
        "validate", help="Full validation: lint + format + typecheck + tests"
    )

    args = parser.parse_args()

    if args.command is None:
        parser.print_help()
        sys.exit(0)

    commands = {
        "test": cmd_test,
        "test-e2e": cmd_test_e2e,
        "render-icons": cmd_render_icons,
        "vendor-mermaid": cmd_vendor_mermaid,
        "lint": cmd_lint,
        "validate": cmd_validate,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()
