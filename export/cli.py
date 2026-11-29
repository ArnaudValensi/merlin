"""``merlin export``: export documents as a static site.

``merlin export md`` writes markdown documents as pages rendered exactly like
the Files page, with their images and, with ``--follow``, the documents they
link, without leaving the entry's git repository. ``--plan`` shows what would
go and what is cut, and writes nothing; ``--json`` prints the same plan as the
stable JSON of ``docs/export.md``.

Exit codes: 0 success, 2 usage error, 1 an unexpected failure while writing.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# Run through cli.py or as a script: both need the repo root on the path.
_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from argparse_help import HelpfulParser  # noqa: E402

from .plan import UsageError, build_plan, human_size  # noqa: E402

PROG = "merlin export"

EPILOG = """
Examples:
  merlin export md docs/guide.md --plan
      what would be exported: the document and its images, links cut
  merlin export md docs/guide.md --follow --plan
      also every markdown document it links, transitively
  merlin export md docs/guide.md --follow --exclude docs/drafts --plan
      the same without docs/drafts/ and what is only reachable through it
  merlin export md docs/guide.md --include docs/data.csv --out /tmp/site
      write the site, with a file that would have been cut
  merlin export md docs/guide.md --plan --json
      the plan as JSON (version 1, documented in docs/export.md)

What goes:
  The documents given (the first is the entry, index.html opens it), every
  image of every exported document, and with --follow every markdown document
  they link. Nothing outside the entry's git repository (a submodule is
  another repository), nothing git ignores; outside any repository, nothing
  outside the entry's directory. Other linked files (PDF, code...) are listed
  and cut unless --include names them. Links to http(s) and mailto stay.

The site:
  One .html page per document, the tree of the sources kept, the renderer in
  merlin-assets/, no request to any other server. No name in it starts with
  '.' or '_'. --out must not exist or be an empty directory: nothing is ever
  deleted or overwritten.
"""


def _build_parser(prog: str) -> argparse.ArgumentParser:
    parser = HelpfulParser(
        prog=prog,
        description="Export documents as a static site.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    sub.required = True
    md = sub.add_parser(
        "md",
        help="Export markdown documents as pages rendered like the Files page",
        description=(
            "Export markdown documents as static pages rendered like Merlin's "
            "Files page, with their images and, with --follow, the documents "
            "they link, within the entry's git repository."
        ),
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    md.add_argument(
        "documents",
        nargs="+",
        metavar="DOC.md",
        help="markdown documents, the first is the entry",
    )
    md.add_argument(
        "--follow",
        action="store_true",
        help="follow links to other markdown documents, transitively",
    )
    md.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="PATH",
        help="leave out a file or a directory and what is only reachable through it (repeatable)",
    )
    md.add_argument(
        "--include",
        action="append",
        default=[],
        metavar="PATH",
        help="add a file that would be cut, whatever the reason (repeatable)",
    )
    md.add_argument(
        "--out",
        metavar="DIR",
        help="write the site there (must not exist, or be empty)",
    )
    md.add_argument(
        "--plan",
        action="store_true",
        help="print what would be exported and write nothing",
    )
    md.add_argument("--json", action="store_true", help="print the plan as JSON")
    return parser


def _usage(prog: str, message: str) -> int:
    print(f"{prog} md: error: {message}", file=sys.stderr)
    return 2


def _check_out(out: str) -> str:
    path = os.path.abspath(os.path.expanduser(out))
    if os.path.lexists(path):
        if not os.path.isdir(path) or os.path.islink(path):
            raise UsageError(f"--out must be a new or empty directory: {out}")
        if os.listdir(path):
            raise UsageError(
                f"--out is not empty (nothing is ever deleted or overwritten): {out}"
            )
    return path


def main(argv: list[str] | None = None, prog: str = PROG) -> int:
    args = _build_parser(prog).parse_args(argv)
    if not args.plan and not args.out:
        return _usage(
            prog, "--out is required to write the site, or --plan to preview it"
        )
    try:
        out = None if args.plan else _check_out(args.out)
        plan = build_plan(args.documents, args.follow, args.exclude, args.include)
    except UsageError as exc:
        return _usage(prog, str(exc))

    if out is not None:
        from .site import write_site

        try:
            written = write_site(plan, out)
        except Exception as exc:  # noqa: BLE001 - any failure while writing is exit 1
            print(f"{prog} md: failed while writing {out}: {exc}", file=sys.stderr)
            return 1
        plan.out = out
        if args.json:
            print(json.dumps(plan.to_json(), indent=2, ensure_ascii=False))
        else:
            print(plan.to_text())
            print(f"Wrote {written.files} files ({human_size(written.bytes)}) to {out}")
        return 0

    if args.json:
        print(json.dumps(plan.to_json(), indent=2, ensure_ascii=False))
    else:
        print(plan.to_text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
