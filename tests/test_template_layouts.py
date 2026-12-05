"""Layout markup the ops-board, photo-catalog, timeline and research-bible
templates rely on (jimemo#fxwe). The CSS does the layout; these pin the
hooks it needs, so a template edit cannot silently drop one."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jimemo._paths import REPO_ROOT
from jimemo.content import load_content
from jimemo.manifest import load_manifest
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
