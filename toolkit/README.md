# jimemo toolkit

The design system every jimemo template renders through: design tokens,
base typography, its components, and their Jinja2 macros. Templates
import the macros and declare which components they use; the renderer
inlines only that CSS into the final single-file page.

The aesthetic is an exhibition catalog, not a dashboard: a white page
and neutral greys, a dyed-indigo accent, prose in the system sans-serif,
and a tracked uppercase "apparatus" voice for labels, captions, and table
headers. Dark
mode is the same page after dark — slate ground, neutral light text.
Print always gets the light palette.

## Files

| File | Purpose |
|---|---|
| `tokens.css` | All custom properties (`--jm-*`). Light on `:root`, dark via `prefers-color-scheme` **and** `[data-theme]` (the attribute wins in both directions). Themes override this file's values. |
| `base.css` | Reset, document defaults, `.jm-container`, `.jm-prose` typography, focus/selection, print rules. |
| `components/<name>.css` | One file per component, loaded only when the template's manifest lists it. |
| `macros.html.j2` | One macro per component. `{% import "macros.html.j2" as ui %}` |
| `page.html.j2` | Base page skeleton templates extend: blocks `title`, `head_extra`, `content`, `footer`; the renderer injects the `<style>` tag through the `styles` variable. No JavaScript, except on pages whose manifest declares charts: the inlined Chart.js library and one renderer-built init script per chart. The renderer also appends the tooltip below when content carries a `title`. |
| `tooltip.js`, `tooltip.css` | The tooltip: one shared box for every element with a `title`, shown on hover and on tap. Fixed text, emitted by the renderer only when a markdown slot carries a `title`; `jimemo check` accepts this script byte-for-byte and no other. |

## Tokens

### Color roles

| Token | Light | Dark | Role |
|---|---|---|---|
| `--jm-bg` | `#ffffff` | `#16181b` | page ground |
| `--jm-surface` | `#ffffff` | `#1e2126` | tiles, cards, code blocks; on the white light page they stand apart by their `--jm-border` hairline |
| `--jm-text` | `#232427` | `#e6e7ea` | ink |
| `--jm-muted` | `#5f6368` | `#9ea2a9` | secondary text, apparatus |
| `--jm-accent` | `#17597a` | `#85b8d3` | dyed indigo (ai): links, markers, kickers |
| `--jm-accent-contrast` | `#ffffff` | `#0e2431` | text on accent fills |
| `--jm-border` | `#dcdee2` | `#34383f` | hairlines |
| `--jm-positive` | `#2f6b46` | `#8ac29c` | moss: gains, good states |
| `--jm-negative` | `#a63d33` | `#dd9182` | bengara: losses, warnings |

### Type

Two voices, three stacks — all system fonts. By default the two voices
share one sans-serif stack and differ by size, case and tracking; the
tokens stay separate so a theme can give prose its own face (a serif, say)
without touching labels.

| Token | Stack | Carries |
|---|---|---|
| `--jm-font-prose` | system-ui (+ Hiragino Kaku Gothic for CJK), the same list as `--jm-font-ui` | content: body, titles, values, tree names |
| `--jm-font-ui` | system-ui (+ Hiragino Kaku Gothic for CJK) | apparatus: labels, captions, dates, table headers — usually uppercase with `--jm-tracking-caps` |
| `--jm-font-mono` | ui-monospace → Menlo/Consolas | code |

Scale (ratio 1.25, anchored at a 17px body): `--jm-text-xs` 0.68rem ·
`sm` 0.85 · `md` 1.0625 · `lg` 1.3281 · `xl` 1.6602 · `2xl` 2.0752 ·
`3xl` 2.594. Leading: `--jm-leading-tight` 1.12, `-snug` 1.4, `-body` 1.72.

### Chart palette

Eight categorical colors, `--jm-chart-1` through `--jm-chart-8`, for charts
built by `src/jimemo/charts.py`. The order (blue, aqua, yellow,
green, violet, red, magenta, orange) is fixed and CVD-optimized — never
reorder it, and never cycle past 8; a 9th series wraps back to slot 1
rather than inventing a hue.

| Slot | Hue | Light | Dark |
|---|---|---|---|
| `--jm-chart-1` | blue | `#2a78d6` | `#3987e5` |
| `--jm-chart-2` | aqua | `#1baf7a` | `#199e70` |
| `--jm-chart-3` | yellow | `#eda100` | `#c98500` |
| `--jm-chart-4` | green | `#008300` | `#008300` |
| `--jm-chart-5` | violet | `#4a3aa7` | `#9085e9` |
| `--jm-chart-6` | red | `#e34948` | `#e66767` |
| `--jm-chart-7` | magenta | `#e87ba4` | `#d55181` |
| `--jm-chart-8` | orange | `#eb6834` | `#d95926` |

Deliberately brand-neutral rather than derived from `--jm-accent`: chart
series need an identity channel distinct from the accent's editorial role
(links, kickers, markers). This is the dataviz skill's reference categorical
palette, unmodified, validated with `dataviz/scripts/validate_palette.js`
against both `--jm-bg` and `--jm-surface` (a chart `<canvas>` has no
background of its own, so it shows whichever surface it sits on):

- **Light** (surface `#ffffff`, page `#ffffff`): lightness band, chroma floor,
  and CVD separation all pass (worst adjacent ΔE 24.2). Three slots (aqua,
  yellow, magenta) fall below 3:1 contrast — a documented WARN, not a
  failure, that obligates a relief channel: Chart.js's own legend plus
  direct labels satisfy this, so no further mitigation is needed.
- **Dark** (surface `#1e2126` or `#16181b`): lightness band, chroma floor,
  and contrast all pass. CVD separation sits in the 8–12 floor band (worst
  adjacent ΔE 10.3) rather than the ≥12 target — legal per the skill only
  with secondary encoding (legend + direct labels), which the chart macro
  already provides.

**Chart.js draws to `<canvas>`, which cannot read CSS custom properties,
so the page reads them for it.** The renderer bakes the light values from
the Python list `charts.DEFAULT_PALETTE` in `src/jimemo/charts.py` into
each chart's config; that list must match this table's **light** values
exactly (`tests/test_charts.py` parses `tokens.css` and asserts the two
stay in sync, and that the dark media-query block matches the
`data-theme="dark"` block). Each chart's init script then swaps every baked
`DEFAULT_PALETTE[i]` for the page's current `--jm-chart-(i+1)` before the
first draw, and repaints when the theme changes (`prefers-color-scheme` or
the `data-theme` attribute). So a chart follows light/dark like the rest of
the page, and a theme that overrides these tokens recolors its charts too.
Print uses the baked light values, as the rest of the page does — so a
theme that overrides these tokens shows its chart colors on screen but
prints the default light palette. Colors a
caller passes through a custom `palette=` are left as built, unless one
equals a `DEFAULT_PALETTE` value. Axis, legend and grid colors follow the
theme the same way: the init script sets Chart.js's page-wide
`Chart.defaults.color` from `--jm-muted` and `Chart.defaults.borderColor`
from `--jm-border`, and a radar's tick-label backdrop
(`Chart.defaults.scale.ticks.backdropColor`, a translucent white by
default) from `--jm-surface`, and repaints them with the series (a chart's own
top-level `color` reaches only its legend in Chart.js 4.5.1, and its
`borderColor` would also recolor doughnut slice borders). A color a caller
sets in a chart's own options still wins; print and an empty token use
Chart.js's own defaults.

### Space, radius, elevation, layout

- `--jm-space-1..8`: 0.25 / 0.5 / 0.75 / 1 / 1.5 / 2.25 / 3.25 / 4.5 rem
- `--jm-radius-sm` 4px · `-md` 8px · `-lg` 14px
- `--jm-shadow-sm`, `--jm-shadow-md` — whispers; `none` in print
- `--jm-content-max` 46rem (reading column) · `--jm-content-wide` 72rem
  (grids and dashboards; `.jm-container--wide`, or `wide=true` in the
  page skeleton context)

## Conventions

- Class naming: `.jm-<component>` block, `__element` children,
  `--modifier` variants (`.jm-badge--positive`).
- Markdown slots render inside a `.jm-prose` wrapper. Components are
  **siblings** of prose blocks, never children, so prose element
  selectors cannot leak into component internals.
- Every component holds up at 360px viewport width and in print; wide
  tables scroll inside `.jm-data-table__scroll`, never the page.
- Nothing in the toolkit imports other stylesheets or references remote
  URLs, and the only script tags are a chart page's inlined Chart.js and
  its renderer-built chart inits, and the tooltip script on a page whose
  content carries a `title` — pages render identically offline.
- Macros validate nothing. A template that passes them values from a
  schema-free `data` slot (for example `data_table` columns and rows,
  `tree` children, `entity_cards` tags and fields) passes whatever the
  content file wrote, because jimemo checks such a slot only for being
  a list (jimemo#m6hw). A wrong shape fails at render time with
  `template referenced an undefined value: ...`, which names the key
  but not its place in the content file. The input shapes documented
  under each component below are the only contract.

## Components and macros

Import once per template:

```jinja
{% import "macros.html.j2" as ui %}
```

### page-header

The masthead: short indigo bar, kicker, prose-voice title, apparatus meta row.

```jinja
{{ ui.page_header("The Wabana Garden in Midsummer",
     kicker="Garden survey",
     subtitle="Thirty flowering plants for the tea room.",
     meta=["Thimphu", "28 June 2026", "30 species"]) }}
```

Titles and subtitles wrap balanced, and a spaced em or en dash is bound
to the word before it with a no-break space, so a line never starts with
the dash. `meta_end=true` adds `jm-page-header--meta-end` when there is
both a subtitle and meta: on a screen at least 900px wide the meta row
sits at the right of the subtitle's line; narrower and in print it stays
under the subtitle. Without it the markup is unchanged.

### card-grid

Catalog entries: 4:3 image plate, prose-voice title, badge, apparatus meta.
The grid packs cards by `auto-fill` at a 14rem minimum. Classes the
photo-catalog template emits directly: `jm-card-grid--columns` fixes the
count at one column, two from 640px and three from 1100px (for a wide
page); `jm-card-grid__intro` holds prose above the grid to the reading
measure; `jm-card-grid__fields` wraps a card's markdown table as a
compact label/value list, and a table there with fewer than three
columns hides its header row from sight (screen readers keep it).

```jinja
{{ ui.card_grid([
     {"title": "Kikyō", "image": "kikyo.jpg", "image_alt": "Balloon flower",
      "text": "Buds swelling on all eight crowns.",
      "meta": "Terrace wall · T-1", "badge": "budding"},
   ]) }}
```

### timeline

Dated events. On a phone, a vertical rail with square markers and the
date above the title; from 700px, a row per event with the date in a
left column and a hairline between events. `badges` entries are strings
or `{label, tone}`; they sit at the right end of the title line, and an
event with badges gets `jm-timeline__item--badged`: an accent marker and
date (other markers are muted). Each item holds `jm-timeline__when`
(marker, date) and `jm-timeline__main` (`jm-timeline__head` with title
and badges, then body and image).

```jinja
{{ ui.timeline([
     {"date": "12 June 2026", "title": "Serrata hedge opens",
      "body": "Ten days ahead of 2025.",
      "badges": [{"label": "in bloom", "tone": "accent"}]},
   ]) }}
```

### data-table

A booktable: heavy rule above, hairline rows, no zebra. Columns are
strings or `{label, key?, num?, total?}`; `num: true` right-aligns the
column, header included, with tabular figures; `total: true` adds `jm-data-table__cell--total` to the
column's header and cells, set in the bold weight and the text color.
Other column keys are ignored. Rows are dicts (looked up by `key`, defaulting to the label)
or positional lists. Always wrapped in a scroll container. On a screen
640px wide or narrower, headers wrap and sit on the rule under the
header row and cells keep less space between columns, so a four- or
five-column numeric table fits a phone; a table that still cannot fit
scrolls inside its container. Print keeps the wide layout.

```jinja
{{ ui.data_table(
     [{"label": "Species"}, {"label": "Height (cm)", "key": "height", "num": true}],
     rows, caption="Measured soil to tip.") }}
```

### figure-block

A mounted plate with a numbered caption. `plain=true` drops the frame.

```jinja
{{ ui.figure_block("east-bed.jpg", alt="The east bed after rain",
     label="Fig. 1", caption="The serrata hedge closes the view.",
     credit="Photograph: survey walk") }}
```

### badge

Outlined tracked label. Tones: default (muted), `accent`, `positive`,
`negative`.

```jinja
{{ ui.badge("in bloom", tone="accent") }}
```

### toc

Contents between hairline rules; top level numbered by CSS counter.
Items nest via `children`.

```jinja
{{ ui.toc([
     {"label": "Overview", "href": "#overview"},
     {"label": "Calendar", "href": "#calendar",
      "children": [{"label": "July onward", "href": "#july"}]},
   ]) }}
```

### evidence

Research-document furniture: an evidence-tag legend (definition-list
grid), background-aside styling for blockquotes inside
`.jm-research-section`, a hairline above each section's heading, an
unresolved-links warning block, and a numbered bibliography that runs in
two columns from 900px (one in print). The legend has a macro; the rest are classes the
research-bible template emits directly.

```jinja
{{ ui.evidence_legend([
     {"tag": "[Author, Year]", "meaning": "An attributed claim."},
     {"tag": "FLAG", "meaning": "A number resting on a single source."},
   ]) }}
```

### tree

Genealogy or hierarchy with hairline connectors; recurses to any
depth. A node is `{label (or name), meta?, note?, children?}`; pass one
node or a list.

```jinja
{{ ui.tree({"label": "Mother plant", "meta": "Kyoto, 2019",
            "children": [{"label": "Cutting A", "meta": "2021 · E-2"}]}) }}
```

### meta-pills

A mono chip row for masthead facts (host, uptime, version). Items are
plain strings.

```jinja
{{ ui.meta_pills(["host: web-01", "uptime 41d", "v0.0.2"]) }}
```

### entity-card

An inventory grid of cards (the ops-board's machine roster): title,
optional badge, tag chips, label/value fields, free text. `variant` in
`accent`/`positive`/`negative` colors the card's leading edge. Cards
fill the row in equal columns (`auto-fit`, 16rem minimum).

```jinja
{{ ui.entity_cards([
     {"title": "web-01", "badge": "live", "badge_tone": "positive",
      "variant": "positive", "tags": ["linux", "always-on"],
      "fields": [{"label": "role", "value": "edge"}]},
   ]) }}
```

### board-section

Class-based, no macro: a labeled band on a board page. The template
emits the classes directly.

```jinja
<section class="jm-board-section">
  <h2 class="jm-board-section__heading">{{ s.heading }}</h2>
  <p class="jm-board-section__note">{{ s.note }}</p>
  ...
</section>
```

### date-rail, dep-graph, owner-tasks

Class-based, no macro: the event-tracker's three bands, laid out by its
template. `date-rail` places each lane's `.jm-rail__mark` on a shared
span from today to the event through the inline custom property `--at`
(0-100%), which the template computes from the dates; a lane's modifier
(`--task`, `--milestone`, `--event`, `--overdue`, `--past`, `--after`)
sets the mark. `dep-graph` paints an inline SVG of `.jm-depgraph__node`
boxes and `.jm-depgraph__edge` arrows from CSS, so themes reach it; a
graph wider than its column scrolls rather than shrinks. `owner-tasks` is a grid
of `.jm-owner` columns, one per person, each an ordered task list.

```jinja
<li class="jm-rail__lane jm-rail__lane--task">
  <div class="jm-rail__label">...</div>
  <div class="jm-rail__track"><span class="jm-rail__mark" style="--at: 42.0%"></span></div>
</li>
```

### chart-block

The chart-dashboard layout cell: a titled block wrapping the `ui.chart`
macro — the only macro that emits a `<script>` (the chart's init call;
the manifest must declare the chart so the renderer injects Chart.js).

```jinja
<section class="jm-chart-block">
  <h2 class="jm-chart-block__title">{{ c.title }}</h2>
  {{ ui.chart(c.id, c.init_js, data=c.data, title=c.title, type=c.type) }}
</section>
```

Pass `type=c.type` and a bar or line chart's canvas sits in a
`<div class="jm-chart-plot jm-chart-plot--sized">` box: 2:1, but never
shorter than 16rem, so on a phone the plot keeps room under its legend
(any column wider than 32rem keeps exactly 2:1). The init script turns
off Chart.js's own aspect ratio for that box, so the canvas fills it.
Without `type`, and for pie, doughnut and radar charts, the canvas is
bare and Chart.js keeps its default shape. Chart.js does not resize a
drawn chart for print, so a page printed from a phone keeps the shape it
had on screen; `jimemo pdf` lays the page out at a desktop width.

With `data` (the renderer's `c.data`, `{labels, series}`) the macro is
static-first: the canvas (and its plot box) starts `hidden` and an open
`<details class="jm-chart-data">` table of every label and value follows
it, so the chart's information survives a reader with scripts disabled
or blocked; the init script unhides the canvas and collapses the table
once the chart is drawn. `ui.chart(c.id, c.init_js)` without `data`
still renders only the canvas and script.

The init script also labels values on the canvas, in `--jm-text` at the
tick-label size: each bar's value above it (below a negative bar; no bar
labels when more than 12 bars are visible or a value is wider than its
bar's slot) and each line's last value
right of its last point, with labels that would overlap pushed apart
inside the plot. Pie, doughnut and radar charts carry no value labels;
the legend stays.

Wrap consecutive blocks in `<div class="jm-chart-grid">` to set them
side by side on a screen at least 900px wide; one chart, or an odd last
one, spans the row. On a page with `wide` set, chart-block keeps direct
`.jm-prose` children at the reading measure.

## Page skeleton

```jinja
{% extends "page.html.j2" %}
{% block title %}My page{% endblock %}
{% block content %} … {% endblock %}
{% block footer %}Rendered with jimemo{% endblock %}
```

Context: `styles` (the `<style>` tag, injected by the renderer),
optional `theme` (`"light"`/`"dark"` pins the theme via `data-theme`;
omit to follow the OS), `lang` (default `en`), `wide` (widens the
column, and the footer with it, so both start at the same left edge).
