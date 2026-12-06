"""The default prose face is the system sans-serif (jimemo#r1t4).

Pins three things about the type tokens in toolkit/tokens.css:

- `--jm-font-prose` is a literal sans-serif stack, the same list as
  `--jm-font-ui`, and names none of the serif faces it replaced;
- it is written out rather than `var(--jm-font-ui)`, so a theme that sets
  only the UI face leaves prose alone;
- no later block (dark mode, print, print-force) redeclares a font
  token, so a theme's `--jm-font-prose` reaches screen and print.
"""

import re
from pathlib import Path

import pytest

from jimemo.inline import assemble_css

ROOT = Path(__file__).resolve().parent.parent
TOOLKIT = ROOT / "toolkit"
TOKENS = (TOOLKIT / "tokens.css").read_text(encoding="utf-8")

SERIF_FACES = ("iowan", "palatino", "georgia", "book antiqua", "mincho", "serif cjk")


def _strip_comments(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _declarations(css, name):
    return [
        " ".join(v.split())
        for v in re.findall(re.escape(name) + r"\s*:\s*([^;]+);", _strip_comments(css))
    ]


PROSE = _declarations(TOKENS, "--jm-font-prose")
UI = _declarations(TOKENS, "--jm-font-ui")


def test_each_font_token_is_declared_once():
    assert len(PROSE) == 1
    assert len(UI) == 1


def test_prose_stack_is_the_system_sans():
    prose = PROSE[0]
    assert prose.startswith("system-ui,")
    assert prose.endswith("sans-serif")
    assert '"Hiragino Kaku Gothic ProN"' in prose
    assert '"Yu Gothic"' in prose


def test_prose_stack_names_no_serif_face():
    prose = PROSE[0].lower()
    for face in SERIF_FACES:
        assert face not in prose
    assert not re.search(r"(^|,)\s*serif\s*$", prose)


def test_prose_is_written_out_not_borrowed_from_ui():
    assert "var(" not in PROSE[0]
    assert PROSE[0] == UI[0]


@pytest.mark.parametrize("name", ["base.css", "print-force.css"])
def test_no_later_block_redeclares_a_font_token(name):
    css = _strip_comments((TOOLKIT / name).read_text(encoding="utf-8"))
    assert "--jm-font-" not in css.replace("var(--jm-font-", "")


def _personal_theme(tmp_path, monkeypatch, name, body):
    home = tmp_path / "home"
    themes = home / ".jimemo" / "themes"
    themes.mkdir(parents=True)
    (themes / f"{name}.css").write_text(body, encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))


def test_theme_prose_override_is_the_last_prose_declaration(tmp_path, monkeypatch):
    _personal_theme(tmp_path, monkeypatch, "serif-prose", ":root { --jm-font-prose: Georgia, serif; }\n")
    css = assemble_css({"components": []}, theme="serif-prose")
    assert _declarations(css, "--jm-font-prose")[-1] == "Georgia, serif"


def test_ui_only_theme_leaves_prose_on_the_default(tmp_path, monkeypatch):
    _personal_theme(tmp_path, monkeypatch, "ui-only", ":root { --jm-font-ui: Arial, sans-serif; }\n")
    css = assemble_css({"components": []}, theme="ui-only")
    assert _declarations(css, "--jm-font-prose") == PROSE
    assert _declarations(css, "--jm-font-ui")[-1] == "Arial, sans-serif"
