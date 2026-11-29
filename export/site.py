"""Writing the static site of a plan (Phase 3 of the markdown export epic).

``write_site(plan, out)`` writes the pages, the files, ``index.html`` and
``merlin-assets/`` into ``out``. Not built yet: ``merlin export md --out``
fails with exit 1 until it is.
"""

from __future__ import annotations

from dataclasses import dataclass

from .plan import Plan


@dataclass
class Written:
    files: int
    bytes: int


def write_site(plan: Plan, out: str) -> Written:
    raise NotImplementedError("writing the site is not built yet, use --plan")
