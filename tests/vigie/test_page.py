"""The panel page assembled from www/panel.html, www/panel.css and www/js/*.js (core/page.py)."""

from pathlib import Path

import pytest

from vigie_core import page  # noqa: E402 - loaded by conftest.py

WWW = Path(__file__).resolve().parents[2] / "custom_components" / "vigie" / "www"


def test_the_real_page_is_one_style_and_one_script():
    html = page.assemble_page(WWW)
    assert "<!-- include" not in html
    assert html.count("<style>") == 1 and html.count("<script>") == 1
    assert html.index("</style>") < html.index("<script>") < html.index("</script>")
    for f in ("function render", "function openZoom", "--bg:"):  # one of each part
        assert f in html


def test_includes_are_replaced_in_place(tmp_path):
    (tmp_path / "js").mkdir()
    (tmp_path / "a.css").write_text("x {}\n")
    (tmp_path / "js" / "b.js").write_text("const b = 1;\n")
    (tmp_path / "panel.html").write_text("<style>\n<!-- include a.css -->\n</style>\n<script>\n"
                                         "  <!-- include js/b.js -->\n</script>\n")
    assert page.assemble_page(tmp_path) == "<style>\nx {}\n</style>\n<script>\nconst b = 1;\n</script>\n"


def test_includes_stay_inside_www(tmp_path):
    (tmp_path / "www").mkdir()
    (tmp_path / "secret.txt").write_text("no")
    (tmp_path / "www" / "panel.html").write_text("<!-- include ../secret.txt -->\n")
    with pytest.raises(ValueError):
        page.assemble_page(tmp_path / "www")


def test_every_script_is_included_once():
    html = (WWW / "panel.html").read_text("utf-8")
    included = page.INCLUDE_RE.findall(html)
    scripts = sorted(f"js/{p.name}" for p in (WWW / "js").glob("*.js"))
    assert sorted(i for i in included if i.startswith("js/")) == scripts
    assert included[-1] == "js/boot.js"  # the start runs once everything is defined
