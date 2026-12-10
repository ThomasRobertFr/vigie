"""The panel page, assembled from its source files.

`www/panel.html` holds the markup; its style and script live in `www/panel.css` and `www/js/*.js`, each
pulled in by a line `<!-- include <path> -->` (a path under `www/`). The result is one page with one
<style> and one <script>, exactly as if it had been written as a single file: the scripts share one scope
and their functions are hoisted across files, so the split changes nothing in the browser.
"""

from __future__ import annotations

import re
from pathlib import Path

INCLUDE_RE = re.compile(r"^[ \t]*<!-- include ([\w./-]+) -->[ \t]*\n?", re.MULTILINE)


def assemble_page(www: Path) -> str:
    """www/panel.html with each include line replaced by that file's text. Raises OSError for a missing
    file and ValueError for a path outside www/."""
    root = www.resolve()

    def include(m: re.Match) -> str:
        path = (root / m.group(1)).resolve()
        if root not in path.parents:
            raise ValueError(f"panel include outside www/: {m.group(1)}")
        return path.read_text("utf-8")

    return INCLUDE_RE.sub(include, (root / "panel.html").read_text("utf-8"))
