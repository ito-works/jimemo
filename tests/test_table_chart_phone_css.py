"""The data-table and chart-block rules a phone relies on (jimemo#zxrm).
A browser measures the result; these pin the rules, so an edit cannot
silently drop one."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jimemo._paths import REPO_ROOT

COMPONENTS = REPO_ROOT / "toolkit" / "components"
TABLE_CSS = (COMPONENTS / "data-table.css").read_text(encoding="utf-8")
CHART_CSS = (COMPONENTS / "chart-block.css").read_text(encoding="utf-8")


def rule(css, selector):
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert match, selector
    return match.group(1)


def media_block(css, query):
    start = css.index("@media " + query + " {")
    depth = 0
    for i in range(start, len(css)):
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
            if depth == 0:
                return css[start:i + 1]
    raise AssertionError(query)


def test_numeric_header_outranks_the_header_rule():
    # `.jm-data-table th` sets text-align: start; the numeric header's
    # selector carries the th too, so it wins and sits over its numbers.
    assert "text-align: end" in rule(TABLE_CSS, ".jm-data-table th.jm-data-table__cell--num")


def test_narrow_tables_wrap_headers_and_tighten_padding_on_screen_only():
    narrow = media_block(TABLE_CSS, "screen and (max-width: 640px)")
    header = rule(narrow, ".jm-data-table th")
    assert "white-space: normal" in header
    assert "vertical-align: bottom" in header
    assert "padding-inline: var(--jm-space-2)" in narrow
    # The outer cells stay flush with the table edge.
    assert "padding-inline-start: 0" in narrow and "padding-inline-end: 0" in narrow
    # Print is not narrow-screen: the print block keeps no such rule.
    assert "white-space" not in media_block(TABLE_CSS, "print")


def test_sized_plot_box_is_two_to_one_with_a_floor_and_a_set_width():
    box = rule(CHART_CSS, ".jm-chart-plot--sized")
    assert "aspect-ratio: 2 / 1" in box
    assert "min-height: 16rem" in box
    # Without a set width the minimum height widens the box past a phone.
    assert "width: 100%" in box
    assert "position: relative" in rule(CHART_CSS, ".jm-chart-plot")


def test_printed_plot_box_follows_the_canvas():
    # Chart.js keeps the canvas's screen size on paper; a 2:1 box at the
    # paper's width would be shorter and the canvas would overlap the
    # block after it.
    box = rule(media_block(CHART_CSS, "print"), ".jm-chart-plot--sized")
    assert "aspect-ratio: auto" in box and "min-height: 0" in box


def test_phone_chart_data_row_headers_tighten():
    narrow = media_block(CHART_CSS, "screen and (max-width: 640px)")
    assert "padding-inline-end: var(--jm-space-2)" in rule(narrow, ".jm-chart-data tbody th")
