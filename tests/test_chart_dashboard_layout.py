"""chart-dashboard layout and the shared header/table changes (jimemo#rkgb).

Side-by-side charts on the wide measure, the period at the right of the
header on wide screens (a page_header modifier only chart-dashboard
asks for), a bold total column in data_table, and a no-break space that
keeps a spaced dash from starting a title line.
"""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jimemo._paths import REPO_ROOT  # noqa: E402
from jimemo.content import load_content  # noqa: E402
from jimemo.manifest import load_manifest  # noqa: E402
from jimemo.render import render_page  # noqa: E402

from jinja2 import Environment, FileSystemLoader  # noqa: E402 (vendored; on path via jimemo.render)

TEMPLATES = REPO_ROOT / "templates"
NBSP = " "


def _ui():
    env = Environment(loader=FileSystemLoader(str(REPO_ROOT / "toolkit")),
                      autoescape=True)
    return env.get_template("macros.html.j2").module


def _sample(name):
    tdir = TEMPLATES / name
    manifest = load_manifest(tdir)
    sample = next(p for p in sorted((tdir / "sample").iterdir())
                  if p.suffix in (".yaml", ".yml", ".md", ".json"))
    return render_page(tdir, load_content(sample, manifest))


# --- data_table: total column ----------------------------------------------

def test_total_column_marks_header_and_every_cell():
    cols = [{"label": "Week", "key": "w"},
            {"label": "Total", "key": "t", "num": True, "total": True}]
    html = str(_ui().data_table(cols, [{"w": "a", "t": "1"}, {"w": "b", "t": "2"}]))
    both = "jm-data-table__cell--num jm-data-table__cell--total"
    assert f'<th scope="col" class="{both}">Total</th>' in html
    assert html.count(f'<td class="{both}">') == 2
    assert '<th scope="col">Week</th>' in html


def test_total_without_num_and_unknown_keys():
    cols = [{"label": "T", "total": True, "colour": "red"}, "Plain"]
    html = str(_ui().data_table(cols, [["1", "2"]]))
    assert '<th scope="col" class="jm-data-table__cell--total">T</th>' in html
    assert '<td class="jm-data-table__cell--total">1</td>' in html
    assert "<td>2</td>" in html
    # An unknown column key is still ignored: it reaches no attribute.
    assert "colour" not in html and "red" not in html


def test_columns_without_total_render_as_before():
    cols = [{"label": "Name"}, {"label": "N", "num": True}, "Plain"]
    html = str(_ui().data_table(cols, [{"Name": "x", "N": "1", "Plain": "p"}]))
    assert '<th scope="col">Name</th>' in html
    assert '<th scope="col" class="jm-data-table__cell--num">N</th>' in html
    assert '<td>x</td>' in html
    assert '<td class="jm-data-table__cell--num">1</td>' in html
    assert "--total" not in html


# --- page_header: meta at the end, dash binding ------------------------------

def test_meta_end_modifier_needs_subtitle_and_meta():
    ui = _ui()
    on = str(ui.page_header("T", subtitle="S", meta=["P"], meta_end=True))
    assert '<header class="jm-page-header jm-page-header--meta-end">' in on
    for kwargs in ({"subtitle": "S", "meta": ["P"]},
                   {"meta": ["P"], "meta_end": True},
                   {"subtitle": "S", "meta_end": True}):
        html = str(ui.page_header("T", **kwargs))
        assert '<header class="jm-page-header">' in html


@pytest.mark.parametrize("dash", ["—", "–"])
def test_spaced_dash_is_bound_to_the_word_before(dash):
    html = str(_ui().page_header(f"Pipeline {dash} Week 3",
                                 subtitle=f"a {dash} b"))
    assert f"Pipeline{NBSP}{dash} Week 3</h1>" in html
    assert f"a{NBSP}{dash} b</p>" in html


def test_unspaced_dash_and_escaping_are_untouched():
    html = str(_ui().page_header("2019–2020 <b> & co"))
    assert "2019–2020 &lt;b&gt; &amp; co</h1>" in html


def test_briefing_title_keeps_the_dash_on_line_one():
    html = _sample("briefing")
    assert f"Peer Review Pipeline{NBSP}— Week 3 Status</h1>" in html
    # The document title is plain text and keeps its ordinary space.
    assert "<title>Peer Review Pipeline — Week 3 Status</title>" in html


@pytest.mark.parametrize("name", sorted(
    p.name for p in TEMPLATES.iterdir() if (p / "template.html.j2").is_file()))
def test_only_chart_dashboard_asks_for_meta_end(name):
    # Every other template calls page_header without the modifier, so its
    # header markup is what it was (jimemo#rkgb, change 4).
    source = (TEMPLATES / name / "template.html.j2").read_text(encoding="utf-8")
    assert ("meta_end=true" in source) == (name == "chart-dashboard")


# --- chart-dashboard page ----------------------------------------------------

def test_chart_dashboard_is_wide_with_charts_in_one_grid():
    html = _sample("chart-dashboard")
    body = html.split("</style>")[-1]
    assert '<main class="jm-container jm-container--wide">' in body
    assert '<header class="jm-page-header jm-page-header--meta-end">' in body
    grid = re.search(r'<div class="jm-chart-grid">(.*?)\n</div>', body, re.S)
    assert grid is not None
    assert grid.group(1).count('<section class="jm-chart-block">') == 2
    assert body.count('<section class="jm-chart-block">') == 2
    # The sample's Total column is marked.
    assert '<th scope="col" class="jm-data-table__cell--num jm-data-table__cell--total">Total</th>' in body


def test_chart_dashboard_css_keeps_prose_measure_and_stacks_narrow():
    css = (REPO_ROOT / "toolkit" / "components" / "chart-block.css").read_text(encoding="utf-8")
    assert re.search(r"\.jm-container--wide > \.jm-prose \{\s*max-width: var\(--jm-content-max\);", css)
    # The two-column grid exists only on a wide screen, never in print.
    grid_rule = css.index("grid-template-columns: repeat(2, minmax(0, 1fr))")
    assert css.rfind("@media screen and (min-width: 900px)", 0, grid_rule) != -1
