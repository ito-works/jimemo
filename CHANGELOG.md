# Changelog

What changed for someone who runs `git pull` on a jimemo clone: what you
will see, and anything you have to do. Newest first. `jimemo --version`
prints the version you have; each released version is tagged `vX.Y.Z`.

## Unreleased

- New template: `event-tracker`, the staff view of an event's open work.
  It takes people, open tasks (owner, due date, `depends_on`) and
  milestones, and draws a dated rail from `today` to `event_date` with
  every due date on it, a dependency graph of blocked tasks, and the
  tasks grouped by owner. Static, no script. Try it with
  `jimemo render event-tracker templates/event-tracker/sample/content.yaml`.
- The default body text, titles and values are set in the system
  sans-serif (system-ui), the face labels and table headers already used,
  in place of the serif stack (Iowan Old Style, Palatino, Georgia,
  Hiragino Mincho). Japanese text uses the Gothic faces (Hiragino Kaku
  Gothic, Yu Gothic). Spacing and sizes are unchanged. Re-render a page
  to pick it up; content files need no change.
  - A page rendered with a theme that sets `--jm-font-prose` keeps its
    face. `import-design` sets it whenever it finds the export's primary
    font; when it finds none it says so in its review notes, and that
    theme's pages get the new default too.
  - To keep the old serif, save this as `~/.jimemo/themes/serif.css`
    and render with `--theme serif`:

    ```css
    :root { --jm-font-prose: "Iowan Old Style", Palatino, "Palatino Linotype", "Book Antiqua", Georgia, "Hiragino Mincho ProN", "Yu Mincho", "Noto Serif CJK JP", serif; }
    ```
- The default page is white with neutral greys, in place of the warm
  off-white "paper" ground and warm-tinted text. Re-render a page to pick
  it up; content files need no change.
  - Light: page `#ffffff`, text `#232427`, secondary text `#5f6368`,
    hairlines `#dcdee2`. Cards stay white and keep their hairline; the
    evidence-legend code chips and research-section asides gain one on
    screen, in light and dark mode.
  - Dark: the ground is unchanged; text and secondary text lose their
    warm cast (`#e6e7ea`, `#9ea2a9`).
  - Print: the same neutral greys (`#18191c`, `#4f5257`, `#c2c4c8`).
  - On screen, a page rendered with an imported theme keeps its look:
    the theme sets every page colour. A hand-written theme that sets
    only some colours gets the new greys for the rest, and every page,
    themed or not, prints in the new greys. To keep the old light look,
    save this as
    `~/.jimemo/themes/paper.css` and render with `--theme paper`:

    ```css
    @media screen and (prefers-color-scheme: light) {
      :root { --jm-bg: #faf9f7; --jm-text: #262521; --jm-muted: #6b6459; --jm-border: #e4e0d8; }
    }
    ```

    The media query keeps a dark-mode visitor on the dark page and leaves
    print to jimemo's print palette.

- Layout review of four templates. Re-render a page to pick these up;
  content files need no change.
  - ops-board: cards fill each row in equal columns. On every wide page
    the footer now starts at the content's left edge.
  - photo-catalog: the page uses the wide measure, three cards per row
    from about 1100px, two from 640px. A card's fields table reads as a
    compact label/value list; a two-column table's header row is hidden
    from sight but kept for screen readers.
  - timeline: from 700px the date sits in a left column beside the title,
    with a hairline between events. An event with a badge shows its date
    and marker in the accent colour and its badge on the title line. A
    personal template that calls `ui.timeline` gets the new markup.
  - research-bible: a hairline and space above each section heading, bold
    labels in the provenance line, and a numbered bibliography in two
    columns from 900px.
- chart-dashboard: the page uses the wide measure and its two charts sit
  side by side on screens 900px and wider (stacked on a phone and in
  print); intro and notes keep the reading width. The period sits at the
  right of the subtitle's line on wide screens. Changes from a layout
  review.
- Charts label their values: each bar carries its value and each line
  ends in its last value, in the page's text color on screen. Bars too
  narrow for their numbers, or more than 12 bars, get no labels. Pages rendered by
  0.0.5 still pass `jimemo check`.
- Tables: a column with `total: true` is set in bold. The chart-dashboard
  sample's Total column uses it.
- Tables: a numeric column's header now sits over its numbers (it was
  set left). On a phone, headers wrap and columns sit closer, so the
  data-dashboard and chart-dashboard tables fit a 390px screen without
  sideways scrolling.
- Charts: a bar or line chart is at least 16rem (256px) tall, so on a
  phone the plot keeps room under its legend; on wider screens it keeps
  its 2:1 shape. A personal template gets this by passing `type=c.type`
  to `ui.chart`. Pages rendered by main since the value labels still
  pass `jimemo check`.
- Page titles: a spaced dash ("Pipeline — Week 3") now stays at the end
  of a line instead of starting the next one.

## 0.0.5 - 2026-11-22

- Tooltips: a `title` on an inline element or a markdown image in your
  content now shows as a themed box on hover and on tap. Pages without a
  `title` are unchanged.
- Japanese text: a soft line break between two Japanese characters no
  longer turns into a space in the rendered page.
- Markdown tables scroll sideways on a phone instead of widening the page,
  and print whole.
- A chart page whose Chart.js cannot run shows only its data table, never
  an empty canvas.
- `~/.jimemo/config.toml` is read with the standard library's `tomllib`;
  the vendored `tomli` is gone. Nothing to do.
- Publishing with the `cloudflare` backend: `jimemo publish setup` now
  creates the `<project>-tombstones` KV namespace and binds it as
  `TOMBSTONES` itself, so the dashboard steps are no longer needed.
  jimemo no longer runs `npx wrangler`, so it never downloads Wrangler:
  install a Wrangler version you choose on `PATH` (for example
  `npm install --global wrangler@4.153.0`), or set
  `JIMEMO_WRANGLER=/path/to/wrangler` to an executable you already have.
  Without one, publishing stops with a message saying so. A deploy
  that fails after the upload keeps the page instead of reporting it lost.
- `jimemo render --lang TAG` sets the page's language, for example
  `--lang ja`. Without it, pages stay `en`.
- Chart axis labels, legend text, grid lines and radar tick labels follow
  the page's light or dark mode. Re-render an older page to get it.
- A theme from `import-design` stays light when the reader's system is in
  dark mode, and its positive and negative badge colours meet WCAG AA
  contrast against the page background. Re-run `import-design` to update a
  theme you imported before.
- `jimemo doctor` warns when the `cloudflare` backend's installed
  middleware or `_headers` differs from this version's copy; run
  `jimemo publish setup --assets-only` to refresh them.
- `install.sh` links the Codex skill only when Codex is installed, and no
  longer creates `~/.codex` on a Mac without it.

## 0.0.4 - 2026-09-30

- You need Python 3.13.6 or newer, a final release. Install one and re-run
  `./install.sh` (or `./install.sh --python /path/to/python3`). The
  installed `jimemo` is now bound to that interpreter, and `jimemo doctor`
  shows which one.
- Every chart page carries a plain data table under the chart, so a reader
  with scripts off still sees the labels and values. Re-render an older
  page to get it.
- Charts follow the page's light or dark mode.
- Diagrams: `jimemo render --figure NAME=file.svg` fills a
  `[[DIAGRAM:NAME]]` paragraph, and a markdown image of a local `.svg` is
  inlined. Both pass through the SVG sanitizer, which names on stderr what
  it removed.
- `import-design --embed-fonts` embeds only the font faces the theme uses.
- `jimemo check` is stricter: some hand-edited pages that passed before
  now fail, for markup a browser would load from outside the page.

## 0.0.3 - 2026-09-15

- The row of big-number stat tiles is gone from every template. A content
  file that still has a `stats:` key now fails with "unknown slot"; move
  those numbers into prose or a table.
- New template: `research-bible`, for long deep-research output.
- An `<a id="...">` in markdown content keeps its `id`, so links to it
  from elsewhere in the page work.
- Publishing with the `cloudflare` backend needs curl 8.3 or newer and the
  API token in the environment for setup and every deploy, and refuses
  to deploy while the Pages project is fail-open. If you publish from more
  than one machine, make the backend's state directory a git repo with an
  `origin` remote; without one, jimemo skips the sync, and a deploy from
  the second machine removes the pages the first one published. Steps:
  [docs/publish-setup.md](docs/publish-setup.md#the-wipe-by-deploy-hazard-and-the-git-fix-read-this).

## 0.0.2 - 2026-07-15

- `jimemo render --pdf`, `-o out.pdf` and `jimemo pdf` write a PDF through
  a locally installed Chrome-family browser; `jimemo check` verifies a page
  is still self-contained after you edit it.
- `jimemo scaffold <template>` writes a fill-in content file.
- New template: `ops-board`, for operational status boards.
- `docs/diagrams.md` explains how to draw an inline-SVG diagram that
  follows the theme.
- `jimemo publish setup` for Cloudflare can be run again safely.

## 0.0.1 - 2026-07-06

First version: `render`, `suggest` and `render auto` turn a template and a
content file into one self-contained HTML page; `publish` posts it to an
unlisted link; `import-design` turns a Claude Design export into a theme;
`install.sh` registers the CLI and the agent skill with each harness it
finds.
