"""Markdown export: ``merlin export md``.

``plan.build_plan`` walks a document's images and links within its git
repository and returns the ``Plan`` (what goes, what is cut and why, the
output names); ``site.write_site`` writes the static site the plan describes.
Neither prints nor parses arguments: ``cli.py`` does, and a route can call the
library the same way later.
"""
