"""Layout markup the ops-board, photo-catalog, timeline and research-bible
templates rely on (jimemo#fxwe). The CSS does the layout; these pin the
hooks it needs, so a template edit cannot silently drop one."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jimemo._paths import REPO_ROOT
from jimemo.content import load_content
from jimemo.manifest import load_manifest
from jimemo.lint import lint_html
from jimemo.render import render_page

TEMPLATES = REPO_ROOT / "templates"


def render_sample(name):
    template_dir = TEMPLATES / name
    sample = next(p for p in sorted((template_dir / "sample").iterdir())
                  if p.suffix in (".md", ".yaml", ".yml", ".json"))
    manifest = load_manifest(template_dir)
    content = load_content(sample, manifest)
    return render_page(template_dir, content, base_dir=sample.parent)


def test_wide_page_footer_shares_the_wide_column():
    assert '<footer class="jm-footer jm-footer--wide">' in render_sample("ops-board")


def test_reading_page_footer_stays_at_reading_measure():
    assert '<footer class="jm-footer">' in render_sample("briefing")


def test_photo_catalog_runs_wide_with_column_grid_and_compact_fields():
    html = render_sample("photo-catalog")
    assert "jm-container--wide" in html
    assert 'class="jm-card-grid jm-card-grid--columns"' in html
    assert 'class="jm-prose jm-card-grid__fields"' in html
    assert 'class="jm-prose jm-card-grid__intro"' in html
    # The header row is hidden from sight by CSS, never removed: screen
    # readers still get "Attribute" and "Value" as column headers.
    assert "<th>Attribute</th>" in html


def test_timeline_marks_badged_events_and_groups_title_with_badge():
    html = render_sample("timeline")
    # The sample badges two of its eight events (2026-06-09, 2026-07-05).
    assert html.count('class="jm-timeline__item jm-timeline__item--badged"') == 2
    assert html.count('class="jm-timeline__head"') == 8
    assert html.count('class="jm-timeline__when"') == 8
    head = html.split("2026-06-09", 1)[1].split('class="jm-timeline__body"', 1)[0]
    assert "jm-timeline__badges" in head


def render_content(name, tmp_path, text):
    template_dir = TEMPLATES / name
    path = tmp_path / "content.yaml"
    path.write_text(text, encoding="utf-8")
    manifest = load_manifest(template_dir)
    html = render_page(template_dir, load_content(path, manifest), base_dir=tmp_path)
    errors, _ = lint_html(html, manifest)
    assert errors == []
    return html


def test_timeline_edge_events_keep_both_columns(tmp_path):
    html = render_content("timeline", tmp_path, """\
title: Edge
events:
  - title: Undated event
    body: No date.
  - date: "2026-12-05T20:32:55.123456789Z"
    badge: milestone
    title: Supercalifragilisticexpialidocious_unbroken_title_of_sixty_chars
""")
    # Every event carries both cells, dated or not, so the 700px grid
    # always has a date cell for column 1 and a main cell for column 2.
    assert html.count('class="jm-timeline__when"') == 2
    assert html.count('class="jm-timeline__main"') == 2
    undated = html.split('class="jm-timeline__when"', 2)[1]
    assert "jm-timeline__date" not in undated.split("jm-timeline__main", 1)[0]


def test_photo_catalog_wide_fields_table_keeps_its_header(tmp_path):
    html = render_content("photo-catalog", tmp_path, """\
title: Edge
images:
  - name: Two columns
    fields: |
      | Attribute | Value |
      |---|---|
      | Season | Spring |
  - name: Three columns
    fields: |
      | Year | Height | Note |
      |---|---|---|
      | 2025 | 8 m | pruned |
""")
    # Both headers stay in the markup; CSS hides only the two-column one.
    for header in ("<th>Attribute</th>", "<th>Year</th>", "<th>Note</th>"):
        assert header in html
