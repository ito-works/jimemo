"""Build and serialize Chart.js configs from content data — safely.

This module is the only path by which content data may reach an inline
``<script>`` in a rendered page, so it is a security boundary (see the
chart-support design note, "The security crux"). Two rules hold everywhere here:

1.  Config is data, never code. The config is a plain Python dict built
    from validated content values and serialized with ``json.dumps``.
    Content strings become JSON string values; content numbers must be
    real int/float. Nothing from content is ever concatenated into JS
    source text.

2.  Breakout defense. ``serialize_chart_config`` escapes every ``<`` in
    the JSON as ``\\u003c`` (a JSON string escape that parses back to
    the same character), so the payload cannot contain ``</script>``,
    ``<script``, or ``<!--`` and therefore cannot terminate the script
    element, open a new one, or start an HTML comment. With the default
    ``ensure_ascii=True`` every non-ASCII character (including the JS
    line separators U+2028/U+2029) is ``\\uXXXX``-escaped too, leaving
    a pure-ASCII string safe to drop verbatim inside ``<script>``.

Chart data contract
-------------------
A chart's ``data_slot`` names a manifest slot of type ``data`` declared
WITHOUT an ``items`` schema. The slot value must be the mapping::

    {"labels": [<label>, ...],                  # 1+ scalar labels
     "series": [{"name": <name>,                # 1+ series
                 "values": [<number>, ...]},    # len == len(labels)
                ...]}

Because manifest v1 ``data`` slots are list-valued (content.py), the
mapping normally arrives wrapped as the single element of the slot
list; content authors write::

    sales_by_quarter:
      - labels: [Q1, Q2, Q3]
        series:
          - {name: Revenue, values: [1200, 1350, 1480]}
          - {name: Costs,   values: [900, 940, 1010]}

``build_chart_config`` accepts the bare mapping or that one-element
list wrapper. Labels and series names are scalars (coerced to str);
values must be finite int/float — anything else is a ContentError
naming the problem, never silently passed into the config.
"""
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .errors import ContentError, ManifestError
from .manifest import CHART_ID_PATTERN, CHART_ID_RE, CHART_TYPES

# The dataviz-toolkit categorical palette (8 hues, fixed CVD-optimized
# order — see the dataviz skill's color-formula.md and palette.md).
# These are the LIGHT-mode values; they must match toolkit/tokens.css's
# --jm-chart-1..8 exactly (tests/test_charts.py checks the two files
# stay in sync). Chart.js renders to <canvas>, which cannot read CSS
# custom properties, so build_chart_config bakes these values into the
# config. At view time the init script (chart_init_js, below) swaps
# each baked value DEFAULT_PALETTE[i] for the page's current
# --jm-chart-(i+1) before the first draw, and again whenever the theme
# changes, so the canvas follows light/dark like the rest of the page.
# The baked values are what a page prints with (print is always light)
# and the fallback when a token is empty.
#
# Cycled per dataset (per slice for pie/doughnut, which color by data
# point rather than by dataset); a 9th series wraps back to slot 1
# rather than inventing a new hue, per the dataviz skill's rule that
# categorical hues are never generated on the fly.
DEFAULT_PALETTE = (
    "#2a78d6",  # blue
    "#1baf7a",  # aqua
    "#eda100",  # yellow
    "#008300",  # green
    "#4a3aa7",  # violet
    "#e34948",  # red
    "#e87ba4",  # magenta
    "#eb6834",  # orange
)


def _coerce_scalar(context: str, value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContentError(
            f"chart data {context} must be text or a number, got {value!r}"
        )
    return str(value)


def _unwrap_slot_value(slot_value: Any) -> Dict[str, Any]:
    # Manifest 'data' slots are list-valued, so the {labels, series}
    # mapping arrives as the single element of the slot list; accept
    # the bare mapping too for direct callers.
    if isinstance(slot_value, list):
        if len(slot_value) != 1 or not isinstance(slot_value[0], dict):
            raise ContentError(
                "chart data slot must contain exactly one "
                "{labels, series} mapping, got a list of "
                f"{len(slot_value)} item(s)"
            )
        slot_value = slot_value[0]
    if not isinstance(slot_value, dict):
        raise ContentError(
            "chart data slot must be a {labels, series} mapping, got "
            f"{type(slot_value).__name__}"
        )
    return slot_value


def _validate_labels(data: Dict[str, Any]) -> List[str]:
    if "labels" not in data:
        raise ContentError("chart data missing required key 'labels'")
    labels = data["labels"]
    if not isinstance(labels, list) or not labels:
        raise ContentError("chart data 'labels' must be a non-empty list")
    return [
        _coerce_scalar(f"labels[{i}]", label) for i, label in enumerate(labels)
    ]


def _validate_series(data: Dict[str, Any], n_labels: int) -> List[Dict[str, Any]]:
    if "series" not in data:
        raise ContentError("chart data missing required key 'series'")
    series = data["series"]
    if not isinstance(series, list) or not series:
        raise ContentError("chart data 'series' must be a non-empty list")

    validated: List[Dict[str, Any]] = []
    for i, entry in enumerate(series):
        if not isinstance(entry, dict):
            raise ContentError(
                f"chart data series[{i}] must be a {{name, values}} object"
            )
        for key in entry:
            if key not in ("name", "values"):
                raise ContentError(
                    f"chart data series[{i}] has unknown key {key!r} "
                    "(allowed: ['name', 'values'])"
                )
        for field in ("name", "values"):
            if field not in entry:
                raise ContentError(
                    f"chart data series[{i}] missing required key {field!r}"
                )
        name = _coerce_scalar(f"series[{i}].name", entry["name"])

        values = entry["values"]
        if not isinstance(values, list):
            raise ContentError(
                f"chart data series[{i}] ({name!r}) 'values' must be a list"
            )
        if len(values) != n_labels:
            raise ContentError(
                f"chart data series[{i}] ({name!r}) has {len(values)} "
                f"values but there are {n_labels} labels"
            )
        for j, value in enumerate(values):
            # bool is an int subclass; a bare true/false in chart data
            # is an authoring mistake, not a number.
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ContentError(
                    f"chart data series[{i}] ({name!r}) values[{j}] must "
                    f"be a number, got {value!r}"
                )
            if isinstance(value, float) and not math.isfinite(value):
                raise ContentError(
                    f"chart data series[{i}] ({name!r}) values[{j}] must "
                    f"be finite, got {value!r}"
                )
        validated.append({"name": name, "values": list(values)})
    return validated


def build_chart_config(
    chart_decl: Dict[str, Any],
    slot_value: Any,
    palette: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Build a Chart.js config dict from a manifest chart declaration
    and the content's data-slot value (shape documented above).

    Raises ManifestError for a bad declaration (load_manifest already
    validates declarations; this re-check keeps the boundary safe for
    direct callers) and ContentError for data that does not fit.
    """
    if not isinstance(chart_decl, dict):
        raise ManifestError(f"chart declaration must be an object, got {chart_decl!r}")
    for field in ("id", "type", "data_slot"):
        if field not in chart_decl:
            raise ManifestError(
                f"chart declaration missing required field {field!r}"
            )
    chart_type = chart_decl["type"]
    if chart_type not in CHART_TYPES:
        raise ManifestError(
            f"chart {chart_decl['id']!r} has invalid type {chart_type!r} "
            f"(must be one of {list(CHART_TYPES)})"
        )

    if palette is None:
        palette = DEFAULT_PALETTE
    if (
        not isinstance(palette, (list, tuple))
        or not palette
        or not all(isinstance(c, str) for c in palette)
    ):
        raise ValueError("palette must be a non-empty sequence of color strings")

    data = _unwrap_slot_value(slot_value)
    for key in data:
        if key not in ("labels", "series"):
            raise ContentError(
                f"chart data has unknown key {key!r} "
                "(allowed: ['labels', 'series'])"
            )
    labels = _validate_labels(data)
    series = _validate_series(data, len(labels))

    datasets: List[Dict[str, Any]] = []
    for i, entry in enumerate(series):
        dataset: Dict[str, Any] = {
            "label": entry["name"],
            "data": entry["values"],
        }
        if chart_type in ("pie", "doughnut"):
            # Chart.js colors these per data point, not per dataset.
            dataset["backgroundColor"] = [
                palette[j % len(palette)] for j in range(len(labels))
            ]
        else:
            color = palette[i % len(palette)]
            dataset["backgroundColor"] = color
            dataset["borderColor"] = color
        datasets.append(dataset)

    config: Dict[str, Any] = {
        "type": chart_type,
        "data": {"labels": labels, "datasets": datasets},
        "options": {},
    }
    # A chart's title is rendered once, by the toolkit block heading
    # (see render.py's `charts` context and the template's <h2>), which
    # reads chart_decl["title"] directly. Chart.js's own title plugin is
    # deliberately left unset here so the title never renders a second
    # time, in Chart.js's own font, inside the canvas.
    return config


# --- the inline init script body -------------------------------------------
# chart_init_js is the ONLY producer of a chart's init <script> body
# (render.py Markup-wraps its output for the chart macro to emit
# verbatim), and parse_chart_init_js is the matching recognizer lint.py
# uses to accept nothing else inside <script> on a chart page. Building
# both from the same three literal segments makes the byte-exact shape a
# single source of truth that render and lint cannot drift apart on.
# The '"), ' separator (with the space) is pinned by the goldens.
#
# The prefix carries a fixed theme runtime (jimemo#7n1f) wrapped around
# the Chart construction: (function(el,cfg){RUNTIME})(<canvas>, <config>);
# It is a literal plus DEFAULT_PALETTE — nothing from content — and it:
#   - remembers each dataset's built colors (O);
#   - before the first draw, replaces every color equal to
#     DEFAULT_PALETTE[i] with the page's computed --jm-chart-(i+1)
#     (empty token -> keep the baked value; any other color, e.g. a
#     direct caller's custom palette, is never touched);
#   - before the first draw, sets Chart.defaults.color (tick, legend
#     text) from --jm-muted and Chart.defaults.borderColor (grid, axis
#     lines) from --jm-border (jimemo#e2sb; why the defaults and not
#     the chart's own options: see _THEME_RUNTIME_HEAD_JS);
#   - repaints series and chrome when prefers-color-scheme changes or <html data-theme>
#     changes, with chart.update("jimemo"): a custom update mode whose
#     transition the runtime sets to duration 0 before construction
#     (options.transitions.jimemo), so the redraw is synchronous and
#     every other animation (load, hover) is left as it was. Not
#     update("none"): in Chart.js 4.5.1 that mode skips refreshing the
#     shared element options bars draw with, so a bar chart kept its old
#     colors on screen. Not toggling options.animation around update():
#     the chart keeps the options resolver built while it was off, so
#     hover animation stayed disabled afterwards (both measured in
#     Chromium);
#   - on beforeprint paints the baked light values (print always uses
#     the light palette, and print-force.css does not set the chart
#     tokens) and Chart.js's own light chrome defaults, and on
#     afterprint goes back to the tokens.
# It contains no "<" (checked at import below), so it cannot close the
# script element it sits in.
#
# The runtime's head up to `new Chart` as jimemo#7n1f wrote it, before
# it read the chart chrome tokens. Frozen: the two older recognized
# shapes below are built from it, so editing it would stop pages that
# jimemo 0.0.3 and 0.0.4 rendered from passing `jimemo check`.
_RUNTIME_HEAD_JS_7N1F = (
    "var P=" + json.dumps(list(DEFAULT_PALETTE), separators=(",", ":")) + ","
    "R=document.documentElement,"
    "O=cfg.data.datasets.map(function(d){return[d.backgroundColor,d.borderColor]}),"
    "ch;"
    "function a(D,p){"
    "var s=p?null:getComputedStyle(R);"
    "function k(c){"
    "var i=s?P.indexOf(c):-1,"
    "v=i==-1?\"\":s.getPropertyValue(\"--jm-chart-\"+(i+1)).trim();"
    "return v||c}"
    "function m(v){return Array.isArray(v)?v.map(k):k(v)}"
    "D.forEach(function(d,i){"
    "d.backgroundColor=m(O[i][0]);"
    "if(O[i][1]!==void 0)d.borderColor=m(O[i][1])})}"
    "function u(p){a(ch.data.datasets,p);ch.update(\"jimemo\")}"
    "a(cfg.data.datasets,!1);"
    "var q=cfg.options=cfg.options||{},t=q.transitions=q.transitions||{};"
    "t.jimemo={animation:{duration:0}};"
    "ch=new Chart(el,cfg);"
)
# The jimemo#e2sb head adds the chart chrome. Chart.js 4.5.1
# routes tick, scale-title and legend text to Chart.defaults.color and
# grid and axis lines to Chart.defaults.borderColor; a chart's own
# top-level options.color reaches only its legend, and its top-level
# options.borderColor also becomes a doughnut's slice borders (both
# measured in Chromium). The theme is page-wide, so b() sets those two
# defaults (L) from --jm-muted and --jm-border, read from the same
# computed style as the series tokens. An empty token, or print, puts
# back the library's own value, which the first chart on the page keeps
# on the Chart constructor (Z) so later charts do not take a token for
# it. A caller's own options.color, borderColor or scale colors still
# win: they sit above the defaults in Chart.js's lookup. No option is
# added to the config, so a pie or doughnut gains no cartesian scales.
# Chart.js copies the defaults' colors into cfg.options.scales when it
# builds a chart, so before the repaint u() puts back the caller's own
# scales (S, a JSON copy taken before construction; deleted when the
# caller set none) and the update merges the new defaults in again.
# A radar's radialLinear scale draws its tick labels over a backdrop
# whose color comes from Chart.defaults.scale.ticks.backdropColor (T),
# a translucent white; --jm-muted text on it would be lower contrast
# than the library's #666, so b() sets it from --jm-surface the same
# way, and a caller's own ticks.backdropColor still wins.
# Frozen like _RUNTIME_HEAD_JS_7N1F: jimemo 0.0.5 emitted this head, and
# the recognized 0.0.5 shape below is built from it.
_RUNTIME_HEAD_JS_E2SB = (
    "var P=" + json.dumps(list(DEFAULT_PALETTE), separators=(",", ":")) + ","
    "R=document.documentElement,"
    "O=cfg.data.datasets.map(function(d){return[d.backgroundColor,d.borderColor]}),"
    "L=Chart.defaults,"
    "T=L.scale.ticks,"
    "Z=Chart.jimemo=Chart.jimemo||[L.color,L.borderColor,T.backdropColor],"
    "ch,S;"
    "function a(D,p){"
    "var s=p?null:getComputedStyle(R);"
    "function k(c){"
    "var i=s?P.indexOf(c):-1,"
    "v=i==-1?\"\":s.getPropertyValue(\"--jm-chart-\"+(i+1)).trim();"
    "return v||c}"
    "function m(v){return Array.isArray(v)?v.map(k):k(v)}"
    "D.forEach(function(d,i){"
    "d.backgroundColor=m(O[i][0]);"
    "if(O[i][1]!==void 0)d.borderColor=m(O[i][1])})}"
    "function b(p){"
    "var s=p?null:getComputedStyle(R);"
    "function g(w,z){return(s?s.getPropertyValue(w).trim():\"\")||z}"
    "L.color=g(\"--jm-muted\",Z[0]);"
    "L.borderColor=g(\"--jm-border\",Z[1]);"
    "T.backdropColor=g(\"--jm-surface\",Z[2])}"
    "function u(p){"
    "a(ch.data.datasets,p);b(p);"
    "if(S===void 0)delete q.scales;else q.scales=JSON.parse(S);"
    "ch.update(\"jimemo\")}"
    "a(cfg.data.datasets,!1);"
    "var q=cfg.options=cfg.options||{},t=q.transitions=q.transitions||{};"
    "S=JSON.stringify(q.scales);"
    "b(!1);"
    "t.jimemo={animation:{duration:0}};"
    "ch=new Chart(el,cfg);"
)


def _replace_once(text: str, old: str, new: str) -> str:
    # The current head is derived from the frozen e2sb head by exact
    # substitutions; each must hit exactly one place or the derivation
    # silently stops meaning what it says.
    if text.count(old) != 1:
        raise AssertionError(f"runtime literal {old!r} occurs {text.count(old)} times")
    return text.replace(old, new)


# Direct value labels (jimemo#rkgb). An inline Chart.js plugin, part of
# the same literal runtime, draws each bar's value above (below, if
# negative) the bar and each line series' last value just right of its
# last point, in --jm-text (X, set by b(); empty token or print -> the
# library's own text color Z[0]) at Chart.js's default font size, the
# size its tick labels use. Line-end labels closer than one label height
# (plus 2px) are pushed apart, with every label's whole height kept
# inside the plot: a downward pass from half a label height below the
# plot's top edge spaces them, an upward pass from half a label height
# above its bottom edge pulls back any pushed too low, and a label whose
# top would then sit above the plot (more series ending together than
# the plot has room for) is dropped; a bar chart with more than 12 visible bars
# draws none, and neither does one where any visible bar's value is
# wider than that bar's slot (the bar's width / 0.9, Chart.js's default
# barPercentage), so narrow bars never get overlapping labels -- canvas
# measureText, not DOM measurement; other chart types draw none. Room for the labels: line
# charts get right padding for the longest last value (estimated from
# its character count, 0.65em a character plus 8px, so the runtime needs
# no DOM text measurement) when the caller set no options.layout of its
# own; a labelled bar chart's value axis gets 15% headroom above its
# largest value (below its most negative one) in afterDataLimits, before
# Chart.js rounds the axis to nice ticks, so a label above the tallest bar
# stays inside the plot instead of running into the legend. Values are
# the config's own numbers, drawn with fillText: canvas text, never
# markup. Contains no "<" (the import-time check below covers it).
_VALUE_LABELS_JS = (
    "var y=cfg.type,h=L.font.size,F=\"600 \"+h+\"px \"+L.font.family;"
    "if(y==\"line\"&&q.layout===void 0){"
    "var N=0;"
    "cfg.data.datasets.forEach(function(d){"
    "N=Math.max(N,String(d.data[d.data.length-1]).length)});"
    "q.layout={padding:{right:Math.ceil(N*h*.65)+8}}}"
    "function C(c){var n=0;"
    "c.data.datasets.forEach(function(d,i){"
    "if(c.isDatasetVisible(i))n+=d.data.length});"
    "return n}"
    "cfg.plugins=(cfg.plugins||[]).concat([{id:\"jimemoValues\","
    "afterDataLimits:function(c,A){"
    "var s=A.scale,g;"
    "if(y!=\"bar\"||s.axis!=\"y\"||C(c)>12)return;"
    "g=(Math.max(s.max,0)-Math.min(s.min,0))*.15;"
    "if(s.max>0)s.max+=g;"
    "if(0>s.min)s.min-=g},"
    "afterDatasetsDraw:function(c){"
    "if(y!=\"line\"&&y!=\"bar\"||y==\"bar\"&&C(c)>12)return;"
    "var x=c.ctx,e=[];"
    "x.save();x.font=F;x.fillStyle=X;"
    "if(y==\"bar\"&&c.data.datasets.some(function(d,i){"
    "return c.isDatasetVisible(i)&&c.getDatasetMeta(i).data.some(function(r,j){"
    "return x.measureText(String(d.data[j])).width>r.width/.9})}))"
    "{x.restore();return}"
    "c.data.datasets.forEach(function(d,i){"
    "if(!c.isDatasetVisible(i))return;"
    "var M=c.getDatasetMeta(i).data,j=M.length-1;"
    "if(y==\"bar\"){"
    "x.textAlign=\"center\";"
    "M.forEach(function(r,j){"
    "var v=d.data[j],w=v>=0;"
    "x.textBaseline=w?\"bottom\":\"top\";"
    "x.fillText(String(v),r.x,w?r.y-4:r.y+4)})}"
    "else if(j>=0)e.push({x:M[j].x,y:M[j].y,t:String(d.data[j])})});"
    "e.sort(function(r,s){return r.y-s.y});"
    "var B=c.chartArea,D=h+2,H=h/2,k;"
    "for(k=0;e.length>k;k++)"
    "e[k].y=Math.max(e[k].y,k?e[k-1].y+D:B.top+H);"
    "for(k=e.length-1;k>=0;k--)"
    "e[k].y=Math.min(e[k].y,k==e.length-1?B.bottom-H:e[k+1].y-D);"
    "x.textAlign=\"left\";x.textBaseline=\"middle\";"
    "e.forEach(function(p){"
    "if(p.y>=B.top+H)x.fillText(p.t,p.x+6,p.y)});"
    "x.restore()}}]);"
)
# The current head: the e2sb head plus the label colour (X, from
# --jm-text, read in b() so it repaints with the theme and falls back
# for print like the other chrome) and the value-label plugin, added
# before construction.
_THEME_RUNTIME_HEAD_JS = _replace_once(
    _replace_once(
        _replace_once(_RUNTIME_HEAD_JS_E2SB, "ch,S;", "ch,S,X;"),
        "T.backdropColor=g(",
        "X=g(\"--jm-text\",Z[0]);T.backdropColor=g(",
    ),
    "t.jimemo={animation:{duration:0}};",
    _VALUE_LABELS_JS + "t.jimemo={animation:{duration:0}};",
)
_THEME_RUNTIME_TAIL_JS = (
    "matchMedia(\"(prefers-color-scheme: dark)\")"
    ".addEventListener(\"change\",function(){u(!1)});"
    "new MutationObserver(function(){u(!1)})"
    ".observe(R,{attributes:!0,attributeFilter:[\"data-theme\"]});"
    "addEventListener(\"beforeprint\",function(){u(!0)});"
    "addEventListener(\"afterprint\",function(){u(!1)})"
)
_THEME_RUNTIME_JS = _THEME_RUNTIME_HEAD_JS + _THEME_RUNTIME_TAIL_JS
_THEME_RUNTIME_JS_7N1F = _RUNTIME_HEAD_JS_7N1F + _THEME_RUNTIME_TAIL_JS
# The script-free fallback toggle (jimemo#s3e6). A chart rendered with
# its data table is static-first: the canvas carries `hidden` and the
# `<details class="jm-chart-data">` right after it is `open`, so a
# reader that disables or CSP-blocks scripts shows the table and no
# empty canvas box. The runtime's first statement unhides the canvas
# (before Chart.js measures it) -- unless Chart.js itself never loaded
# (a browser that cannot run the bundle), in which case the runtime
# stops there and the page stays exactly as a script-free reader sees
# it; the statement right after `new Chart`
# -- before any theme listener is registered, so a failure there cannot
# strand an open duplicate under a drawn chart -- collapses that details
# to its one-line summary. If the construction throws, the table stays
# open. A canvas with no table
# (a template calling ui.chart without data) has no `hidden` to clear
# and no such sibling, so both statements are no-ops there.
#
# The plot box (jimemo#zxrm). ui.chart wraps the canvas in
# <div class="jm-chart-plot">, which carries `hidden` too when the
# canvas does, so a script-free reader sees no empty box; the opening
# statement unhides it with the canvas. For a bar or line chart the
# wrapper also carries jm-chart-plot--sized, which chart-block.css gives
# a 2:1 shape with a minimum height, and the runtime turns off Chart.js's
# maintainAspectRatio so the canvas fills that box instead of keeping
# 2:1 at every width (the only way to make a chart taller on a phone:
# with the aspect ratio on, Chart.js sets the height from the width
# whatever CSS the box has). The fallback table then follows the
# wrapper, not the canvas. A canvas outside such a wrapper (a template
# that draws its own canvas) keeps Chart.js's defaults and looks for the
# table right after the canvas, as before.
_FALLBACK_OPEN_JS = (
    "if(typeof Chart!=\"function\")return;"
    "var p=el.parentNode,"
    "w=p&&p.classList&&p.classList.contains(\"jm-chart-plot\")?p:null;"
    "el.hidden=!1;"
    "if(w){w.hidden=!1;"
    "if(w.classList.contains(\"jm-chart-plot--sized\"))"
    "(cfg.options=cfg.options||{}).maintainAspectRatio=!1}"
)
_FALLBACK_CLOSE_JS = (
    "var f=(w||el).nextElementSibling;"
    "if(f&&f.classList.contains(\"jm-chart-data\"))f.open=!1;"
)
# The jimemo#s3e6 toggle as every generation from 0.0.4 through
# jimemo#rkgb emitted it, before the plot box: frozen for the
# recognized-only shapes below.
_FALLBACK_OPEN_JS_S3E6 = "if(typeof Chart!=\"function\")return;el.hidden=!1;"
_FALLBACK_CLOSE_JS_S3E6 = (
    "var f=el.nextElementSibling;"
    "if(f&&f.classList.contains(\"jm-chart-data\"))f.open=!1;"
)
_INIT_JS_PREFIX = (
    "(function(el,cfg){" + _FALLBACK_OPEN_JS + _THEME_RUNTIME_HEAD_JS
    + _FALLBACK_CLOSE_JS + _THEME_RUNTIME_TAIL_JS
    + "})(document.getElementById(\""
)
_INIT_JS_MIDDLE = '"), '
_INIT_JS_SUFFIX = ');'

if "<" in _INIT_JS_PREFIX + _INIT_JS_MIDDLE + _INIT_JS_SUFFIX:
    raise AssertionError(
        "chart init literals must not contain '<': they are emitted "
        "verbatim inside a <script> element"
    )


def _init_js_re(prefix: str) -> "re.Pattern[str]":
    return re.compile(
        re.escape(prefix)
        + "(" + CHART_ID_PATTERN + ")"
        + re.escape(_INIT_JS_MIDDLE)
        + "(.*)"
        + re.escape(_INIT_JS_SUFFIX),
        re.ASCII | re.DOTALL,
    )


_INIT_JS_RE = _init_js_re(_INIT_JS_PREFIX)

# The jimemo#7n1f shape: the theme runtime without the fallback toggle,
# emitted by jimemo 0.0.3 and earlier since 7n1f. Recognized, never
# emitted, so pages rendered before jimemo#s3e6 keep passing
# `jimemo check` / publish / pdf. Built from the same literal as the
# current shape, so the two cannot drift apart.
_THEME_INIT_JS_PREFIX = (
    "(function(el,cfg){" + _THEME_RUNTIME_JS_7N1F + "})(document.getElementById(\""
)
_THEME_INIT_JS_RE = _init_js_re(_THEME_INIT_JS_PREFIX)

# The jimemo#s3e6 shape: the fallback toggle around the 7n1f runtime,
# emitted by jimemo 0.0.4 before the runtime read the chart chrome
# tokens (jimemo#e2sb). Recognized, never emitted, so pages it rendered
# keep passing `jimemo check` / publish / pdf.
_FALLBACK_INIT_JS_PREFIX = (
    "(function(el,cfg){" + _FALLBACK_OPEN_JS_S3E6 + _RUNTIME_HEAD_JS_7N1F
    + _FALLBACK_CLOSE_JS_S3E6 + _THEME_RUNTIME_TAIL_JS
    + "})(document.getElementById(\""
)
_FALLBACK_INIT_JS_RE = _init_js_re(_FALLBACK_INIT_JS_PREFIX)

# The jimemo#e2sb shape: the fallback toggle around the runtime that
# reads the chart chrome tokens, emitted by jimemo 0.0.5 before the
# runtime drew value labels (jimemo#rkgb). Recognized, never emitted, so
# pages it rendered keep passing `jimemo check` / publish / pdf.
_E2SB_INIT_JS_PREFIX = (
    "(function(el,cfg){" + _FALLBACK_OPEN_JS_S3E6 + _RUNTIME_HEAD_JS_E2SB
    + _FALLBACK_CLOSE_JS_S3E6 + _THEME_RUNTIME_TAIL_JS
    + "})(document.getElementById(\""
)
_E2SB_INIT_JS_RE = _init_js_re(_E2SB_INIT_JS_PREFIX)

# The jimemo#rkgb shape: the value-label runtime with the s3e6 toggle,
# emitted by main between jimemo#rkgb and jimemo#zxrm (after 0.0.5, never
# in a release) before the plot box. Recognized, never emitted, so pages
# rendered then keep passing `jimemo check` / publish / pdf.
_RKGB_INIT_JS_PREFIX = (
    "(function(el,cfg){" + _FALLBACK_OPEN_JS_S3E6 + _THEME_RUNTIME_HEAD_JS
    + _FALLBACK_CLOSE_JS_S3E6 + _THEME_RUNTIME_TAIL_JS
    + "})(document.getElementById(\""
)
_RKGB_INIT_JS_RE = _init_js_re(_RKGB_INIT_JS_PREFIX)

# The init shape before jimemo#7n1f: the bare construction, no theme
# runtime. parse_chart_init_js still RECOGNIZES it so a page rendered by
# an older jimemo keeps passing `jimemo check` / publish / pdf. It was
# already accepted before, so this widens nothing; chart_init_js never
# emits it.
_LEGACY_INIT_JS_PREFIX = 'new Chart(document.getElementById("'
_LEGACY_INIT_JS_RE = _init_js_re(_LEGACY_INIT_JS_PREFIX)


def chart_init_js(chart_id: str, config_json: str) -> str:
    """The full JavaScript body of the single inline ``<script>`` that
    initializes one chart::

        (function(el,cfg){<theme runtime>})(document.getElementById("<id>"), <config_json>);

    The theme runtime (see _THEME_RUNTIME_JS) builds the chart with
    ``new Chart(el, cfg)`` after mapping the baked palette onto the
    page's current --jm-chart-N tokens and setting Chart.js's chrome
    defaults from --jm-muted / --jm-border, and repaints on theme changes.

    ``chart_id`` must be a manifest-validated chart id and
    ``config_json`` must be serialize_chart_config output; both are
    re-checked here because this text is emitted verbatim inside a
    script element and this module is the security boundary.
    """
    if not isinstance(chart_id, str) or not CHART_ID_RE.match(chart_id):
        raise ManifestError(
            f"chart id {chart_id!r} does not match {CHART_ID_RE.pattern} "
            "and cannot be embedded in an init script"
        )
    if "<" in config_json:
        raise ValueError(
            "config_json contains a raw '<' — it must be "
            "serialize_chart_config output, which \\u003c-escapes every '<'"
        )
    return _INIT_JS_PREFIX + chart_id + _INIT_JS_MIDDLE + config_json + _INIT_JS_SUFFIX


def parse_chart_init_js(script_body: str) -> Optional[Tuple[str, str]]:
    """``(chart_id, config_json)`` if ``script_body`` has exactly the
    byte shape chart_init_js emits — or one of the five older shapes kept
    so older rendered pages still pass: the jimemo#rkgb shape from before
    the plot box (jimemo#zxrm), the jimemo#e2sb shape from before
    the runtime drew value labels (jimemo#rkgb), the jimemo#s3e6 shape from before
    the runtime read chart chrome tokens (jimemo#e2sb), the jimemo#7n1f
    theme runtime without the s3e6 fallback toggle, and the pre-7n1f
    ``new Chart(document.getElementById("<id>"), <config_json>);`` —
    else None. Recognition only —
    the caller (lint) still judges whether the id is declared and the
    config text is the safe-serialized form."""
    match = _INIT_JS_RE.fullmatch(script_body)
    if match is None:
        match = _RKGB_INIT_JS_RE.fullmatch(script_body)
    if match is None:
        match = _E2SB_INIT_JS_RE.fullmatch(script_body)
    if match is None:
        match = _FALLBACK_INIT_JS_RE.fullmatch(script_body)
    if match is None:
        match = _THEME_INIT_JS_RE.fullmatch(script_body)
    if match is None:
        match = _LEGACY_INIT_JS_RE.fullmatch(script_body)
    if match is None:
        return None
    return match.group(1), match.group(2)


def serialize_chart_config(config: Dict[str, Any]) -> str:
    """Serialize a chart config to a JSON string safe to embed verbatim
    inside an inline ``<script>`` element.

    The breakout defense: every ``<`` becomes the JSON string escape
    ``\\u003c``, so the output cannot contain ``</script>``,
    ``<script``, or ``<!--``. ``json.loads`` on the result recovers the
    original data exactly.
    """
    text = json.dumps(config, separators=(",", ":"), allow_nan=False)
    # ensure_ascii=True (the default above) already \uXXXX-escapes all
    # non-ASCII, including the JS line separators U+2028/U+2029; these
    # replaces are belt-and-braces should that ever change.
    text = text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return text.replace("<", "\\u003c")


# --- the vendored library's inline text -------------------------------------
# The ONE function that turns the vendored Chart.js bundle on disk into
# the text a page inlines into its library <script>. render.py's
# chart_lib context value and lint.py's script-body allowlist both call
# this, so "the inlined library" can never mean two different things to
# the renderer and the linter.

# Matches the bundle's trailing sourceMappingURL comment (current and
# legacy `//@` spellings) only when it is the last thing in the file,
# together with any trailing newline(s) — never elsewhere in the text.
_SOURCE_MAPPING_URL_RE = re.compile(
    r"[ \t]*//[#@][ \t]*sourceMappingURL=\S*[ \t]*\r?\n*\Z"
)


def chart_lib_inline_text(bundle_path: Path) -> str:
    """The vendored Chart.js bundle at `bundle_path`, as text ready to
    inline verbatim inside a page's library ``<script>`` element.

    The shipped bundle ends with a ``//# sourceMappingURL=...`` comment
    naming a ``.map`` file jimemo does not vendor or ship; left in, an
    inlined page can make the browser's devtools attempt (and fail) a
    fetch for it — a self-containment leak even though it never blocks
    rendering. That comment, and only that comment, is stripped here, at
    INLINE time: the vendored file on disk (and its SHA256SUMS entry) is
    never touched, so the checksum-verified integrity guarantee doctor
    checks holds unchanged.

    Re-runs the breakout defense after stripping (the same one the
    vendored file itself must already satisfy, checked here again as
    defense in depth): the result must contain neither ``</script`` nor
    ``<!--``, either of which could close or hide the enclosing
    ``<script>`` element.

    Raises OSError if `bundle_path` cannot be read, and ContentError if
    the (stripped) text still contains a breakout sequence.
    """
    text = bundle_path.read_text(encoding="utf-8")
    text = _SOURCE_MAPPING_URL_RE.sub("", text)
    if "</script" in text.lower() or "<!--" in text:
        raise ContentError(
            f"vendored Chart.js at {bundle_path} contains '</script' "
            "or '<!--' and cannot be inlined safely"
        )
    return text
