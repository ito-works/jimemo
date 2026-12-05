"""Direct value labels (jimemo#rkgb), executed.

The chart init runtime adds an inline Chart.js plugin that draws each
bar's value and each line series' last value on the canvas. These tests
run the REAL init body under node: a stub Chart records the config it is
built with, then the test calls the captured plugin's afterDatasetsDraw
with a fake chart whose context records every fillText. The browser
check (real Chart.js, real canvas) is done at review time with
screenshots; this pins the logic in the suite. Skipped without node.
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jimemo.charts import (  # noqa: E402
    build_chart_config,
    chart_init_js,
    serialize_chart_config,
)

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

TEXT = {"--jm-text": "#ece8e1"}

# Reads {body, points, hidden, steps} on stdin. points[i] is the list of
# {x, y} element positions for dataset i; hidden lists hidden dataset
# indexes; steps are "beforeprint" / "afterprint" fired before drawing.
# Prints {plugins, layout, draws: [{t, x, y, align, baseline, font,
# fill}], saved, restored}.
DRIVER = r"""
let input = "";
process.stdin.on("data", d => { input += d; });
process.stdin.on("end", () => {
  const {body, tokens, points, hidden, steps, scales, area} = JSON.parse(input);
  const listeners = {};
  global.document = {documentElement: {}, getElementById: id => ({id, hidden: true,
    nextElementSibling: null})};
  global.getComputedStyle = () => ({getPropertyValue: n => tokens[n] || ""});
  global.matchMedia = () => ({addEventListener: () => {}});
  global.MutationObserver = function () { this.observe = () => {}; };
  global.addEventListener = (t, fn) => { (listeners[t] = listeners[t] || []).push(fn); };
  let built = null;
  global.Chart = function (el, cfg) {
    built = cfg;
    this.data = cfg.data;
    this.update = () => {};
  };
  global.Chart.defaults = {color: "#666", borderColor: "rgba(0,0,0,0.1)",
    font: {size: 12, family: "Helvetica"},
    scale: {ticks: {backdropColor: "rgba(255, 255, 255, 0.75)"}}};
  eval(body);
  for (const s of steps) (listeners[s] || []).forEach(fn => fn());
  const draws = [];
  let saved = 0, restored = 0;
  const ctx = {
    save() { saved += 1; }, restore() { restored += 1; },
    // 7px a character: 600 12px digits are about that wide.
    measureText(t) { return {width: String(t).length * 7}; },
    fillText(t, x, y) {
      draws.push({t, x, y, align: this.textAlign, baseline: this.textBaseline,
                  font: this.font, fill: this.fillStyle});
    },
  };
  const chart = {
    ctx,
    chartArea: area,
    data: built.data,
    isDatasetVisible: i => !hidden.includes(i),
    getDatasetMeta: i => ({data: points[i] || []}),
  };
  const plugins = (built.plugins || []).map(p => p.id);
  const limits = scales.map(sc => {
    const scale = Object.assign({}, sc);
    (built.plugins || []).forEach(p => p.afterDataLimits && p.afterDataLimits(chart, {scale}));
    return {axis: scale.axis, min: scale.min, max: scale.max};
  });
  (built.plugins || []).forEach(p => p.afterDatasetsDraw && p.afterDatasetsDraw(chart));
  console.log(JSON.stringify({plugins, layout: built.options.layout || null,
                              limits, draws, saved, restored}));
});
"""


def run(config, points, tokens=TEXT, hidden=(), steps=(), scales=(),
        area=None):
    body = chart_init_js("c1", serialize_chart_config(config))
    proc = subprocess.run(
        [NODE, "-e", DRIVER],
        input=json.dumps({"body": body, "tokens": tokens, "points": points,
                          "hidden": list(hidden), "steps": list(steps),
                          "scales": list(scales),
                          "area": area or {"top": 0, "bottom": 1000}}),
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def config(chart_type, labels, series):
    decl = {"id": "c1", "type": chart_type, "data_slot": "d"}
    data = {"labels": labels,
            "series": [{"name": n, "values": v} for n, v in series]}
    return build_chart_config(decl, data)


LINE = config("line", ["a", "b", "c"], [
    ("Organic", [120, 140, 168]),
    ("Paid", [95, 110, 124]),
    ("Referral", [40, 50, 58]),
])


def line_points(*last_ys):
    return [[{"x": 10, "y": 300}, {"x": 50, "y": 300}, {"x": 90, "y": y}] for y in last_ys]


def test_line_ends_carry_their_last_values_in_the_text_token():
    out = run(LINE, line_points(20, 60, 200))
    assert out["plugins"] == ["jimemoValues"]
    assert [(d["t"], d["x"], d["y"]) for d in out["draws"]] == [
        ("168", 96, 20), ("124", 96, 60), ("58", 96, 200)]
    assert {(d["align"], d["baseline"], d["fill"], d["font"]) for d in out["draws"]} == {
        ("left", "middle", "#ece8e1", "600 12px Helvetica")}
    assert out["saved"] == out["restored"] == 1


def test_line_ends_within_a_label_height_are_pushed_apart():
    # Paid ends 3px under Organic, Referral 3px under that: each moves
    # down to one label height (12px) + 2px below the label above it.
    out = run(LINE, line_points(100, 103, 106))
    assert [(d["t"], d["y"]) for d in out["draws"]] == [
        ("168", 100), ("124", 114), ("58", 128)]


def test_line_ends_at_the_plot_bottom_are_pulled_up_inside_it():
    # All three end on the x axis (bottom 300): the downward pass would
    # push two below the plot, so the stack is rebuilt upward from half a
    # label height (6px) above it; every label's 12px fits in the plot.
    out = run(LINE, line_points(300, 300, 300), area={"top": 20, "bottom": 300})
    ys = [d["y"] for d in out["draws"]]
    assert ys == [266, 280, 294]
    assert all(20 <= y - 6 and y + 6 <= 300 for y in ys)


def test_a_line_ending_on_the_plot_top_keeps_its_label_inside():
    out = run(LINE, line_points(20, 200, 300), area={"top": 20, "bottom": 300})
    assert [d["y"] for d in out["draws"]] == [26, 200, 294]


def test_labels_that_cannot_fit_in_the_plot_are_dropped():
    # A plot from y=20 to y=40 holds one 12px label whole (centres 26 to
    # 34); two need 26px. The stack ends at 34, 20, 6: only 34 is drawn.
    out = run(LINE, line_points(40, 40, 40), area={"top": 20, "bottom": 40})
    assert [d["y"] for d in out["draws"]] == [34]


def test_line_order_follows_position_not_dataset_order():
    out = run(LINE, line_points(150, 20, 148))
    assert [(d["t"], d["y"]) for d in out["draws"]] == [
        ("124", 20), ("58", 148), ("168", 162)]


def test_line_padding_fits_the_longest_last_value():
    out = run(LINE, line_points(1, 2, 3))
    # 3 characters x 12px x 0.65 = 23.4 -> 24, + 8.
    assert out["layout"] == {"padding": {"right": 32}}


def test_hidden_series_is_not_labelled():
    out = run(LINE, line_points(20, 60, 200), hidden=[1])
    assert [d["t"] for d in out["draws"]] == ["168", "58"]


BAR = config("bar", ["Starter", "Growth", "Scale", "Enterprise"],
             [("MRR", [18, 34, 27, -21])])


def bar_points(n, width=60):
    return [{"x": 100 * i, "y": 50 + i, "width": width} for i in range(n)]


def test_each_bar_carries_its_value_above_and_negative_below():
    out = run(BAR, [bar_points(4)])
    assert [(d["t"], d["x"], d["y"], d["baseline"]) for d in out["draws"]] == [
        ("18", 0, 46, "bottom"), ("34", 100, 47, "bottom"),
        ("27", 200, 48, "bottom"), ("-21", 300, 57, "top")]
    assert {d["align"] for d in out["draws"]} == {"center"}
    assert out["layout"] is None


def test_bar_value_axis_gets_headroom_for_its_labels():
    # 15% of the span from zero, added before Chart.js rounds to nice
    # ticks, so the label over the tallest bar stays inside the plot.
    out = run(BAR, [bar_points(4)], scales=[
        {"axis": "x", "min": 0, "max": 3},
        {"axis": "y", "min": -21, "max": 34},
    ])
    x, y = out["limits"]
    assert x == {"axis": "x", "min": 0, "max": 3}
    assert y["axis"] == "y"
    assert y["max"] == pytest.approx(34 + 55 * 0.15)
    assert y["min"] == pytest.approx(-21 - 55 * 0.15)
    positive = run(BAR, [bar_points(4)], scales=[{"axis": "y", "min": 18, "max": 34}])
    assert positive["limits"][0]["max"] == pytest.approx(34 * 1.15)
    assert positive["limits"][0]["min"] == 18


def test_line_and_unlabelled_bar_axes_keep_their_limits():
    y = {"axis": "y", "min": 40, "max": 168}
    assert run(LINE, line_points(1, 2, 3), scales=[y])["limits"] == [y]
    labels = [f"l{i}" for i in range(13)]
    many = config("bar", labels, [("a", list(range(13)))])
    assert run(many, [bar_points(13)], scales=[y])["limits"] == [y]


def test_more_than_twelve_bars_draw_no_labels():
    labels = [f"l{i}" for i in range(7)]
    two = config("bar", labels, [("a", list(range(7))), ("b", list(range(7)))])
    out = run(two, [bar_points(7), bar_points(7)])
    assert out["draws"] == [] and out["saved"] == 0
    # Hiding one series brings the visible count to 7: labels return.
    out = run(two, [bar_points(7), bar_points(7)], hidden=[1])
    assert len(out["draws"]) == 7


def test_bars_too_narrow_for_a_value_draw_no_labels():
    # "-21" is 21px wide; its slot is width / 0.9. At width 18 the slot
    # is 20px: no bar is labelled, and the context is restored.
    out = run(BAR, [bar_points(4, width=18)])
    assert out["draws"] == []
    assert out["saved"] == out["restored"] == 1
    # At width 19 the slot is 21.1px: every value fits.
    assert len(run(BAR, [bar_points(4, width=19)])["draws"]) == 4


def test_twelve_bars_are_still_labelled():
    labels = [f"l{i}" for i in range(12)]
    out = run(config("bar", labels, [("a", list(range(12)))]), [bar_points(12)])
    assert len(out["draws"]) == 12


@pytest.mark.parametrize("chart_type", ["pie", "doughnut", "radar"])
def test_other_chart_types_draw_nothing_and_gain_no_layout(chart_type):
    cfg = config(chart_type, ["a", "b"], [("s", [1, 2])])
    out = run(cfg, [bar_points(2)])
    assert out["draws"] == []
    assert out["layout"] is None


def test_a_caller_layout_is_left_alone():
    cfg = dict(BAR, options={"layout": {"padding": 3}})
    out = run(cfg, [bar_points(4)])
    assert out["layout"] == {"padding": 3}
    assert len(out["draws"]) == 4


def test_empty_text_token_and_print_use_the_library_text_color():
    assert {d["fill"] for d in run(BAR, [bar_points(4)], tokens={})["draws"]} == {"#666"}
    out = run(BAR, [bar_points(4)], steps=["beforeprint"])
    assert {d["fill"] for d in out["draws"]} == {"#666"}
    out = run(BAR, [bar_points(4)], steps=["beforeprint", "afterprint"])
    assert {d["fill"] for d in out["draws"]} == {"#ece8e1"}
