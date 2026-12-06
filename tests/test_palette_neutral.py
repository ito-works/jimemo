"""The default palette is a white page with neutral greys (jimemo#6hh0).

Pins three things about the neutral colour roles in toolkit/tokens.css and
the forced-light print palette (toolkit/base.css, toolkit/print-force.css):

- no warm cast: red never exceeds blue by more than 3 (accent, status and
  chart colours are not neutral roles and are not checked);
- each pair of blocks that must agree does agree;
- WCAG contrast never drops below what the warm palette it replaced had,
  computed exactly from the old colour pairs, not from rounded figures.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOKENS = (ROOT / "toolkit" / "tokens.css").read_text(encoding="utf-8")
BASE = (ROOT / "toolkit" / "base.css").read_text(encoding="utf-8")
PRINT_FORCE = (ROOT / "toolkit" / "print-force.css").read_text(encoding="utf-8")

NEUTRAL = ("--jm-bg", "--jm-surface", "--jm-text", "--jm-muted", "--jm-border")


def _strip_comments(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _block(css, opener):
    """The declarations of the first rule whose text starts with `opener`,
    up to its matching close brace."""
    css = _strip_comments(css)
    start = css.index(opener)
    i = css.index("{", start) + 1
    depth = 1
    j = i
    while depth:
        if css[j] == "{":
            depth += 1
        elif css[j] == "}":
            depth -= 1
        j += 1
    body = css[i : j - 1]
    return dict(re.findall(r"(--jm-[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", body))


def _media_dark_root(css):
    css = _strip_comments(css)
    media = css.index("@media (prefers-color-scheme: dark)")
    return _block(css[media:], ":root")


def _print_root(css):
    css = _strip_comments(css)
    media = css.index("@media print")
    return _block(css[media:], ":root,")


LIGHT = _block(TOKENS, ":root {")
LIGHT_EXPLICIT = _block(TOKENS, ':root[data-theme="light"]')
DARK_MEDIA = _media_dark_root(TOKENS)
DARK_EXPLICIT = _block(TOKENS, ':root[data-theme="dark"]')
PRINT_BASE = _print_root(BASE)
PRINT_FORCE_ROOT = _print_root(PRINT_FORCE)


def _rgb(hexcolor):
    h = hexcolor.lstrip("#")
    return tuple(int(h[k : k + 2], 16) for k in (0, 2, 4))


def _luminance(hexcolor):
    def chan(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (chan(c) for c in _rgb(hexcolor))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# The warm palette this replaced, frozen: each new pair must reach at least
# the contrast of its old counterpart.
OLD_LIGHT = {"--jm-bg": "#faf9f7", "--jm-surface": "#ffffff", "--jm-text": "#262521",
             "--jm-muted": "#6b6459", "--jm-border": "#e4e0d8"}
OLD_DARK = {"--jm-bg": "#16181b", "--jm-surface": "#1e2126", "--jm-text": "#e9e5dc",
            "--jm-muted": "#a29b8d"}
OLD_PRINT = {"--jm-bg": "#ffffff", "--jm-text": "#1c1a17", "--jm-muted": "#57524a",
             "--jm-border": "#c9c4bb"}


def test_blocks_parse_every_neutral_role():
    for block in (LIGHT, LIGHT_EXPLICIT, DARK_MEDIA, DARK_EXPLICIT, PRINT_BASE, PRINT_FORCE_ROOT):
        assert set(NEUTRAL) <= set(block), block


def test_light_page_is_white():
    assert LIGHT["--jm-bg"].lower() == "#ffffff"
    assert LIGHT_EXPLICIT["--jm-bg"].lower() == "#ffffff"


@pytest.mark.parametrize("a,b,label", [
    (LIGHT, LIGHT_EXPLICIT, "light :root vs [data-theme=light]"),
    (DARK_MEDIA, DARK_EXPLICIT, "dark media vs [data-theme=dark]"),
    (PRINT_BASE, PRINT_FORCE_ROOT, "print base.css vs print-force.css"),
])
def test_paired_blocks_agree_on_neutral_roles(a, b, label):
    assert {k: a[k].lower() for k in NEUTRAL} == {k: b[k].lower() for k in NEUTRAL}, label


@pytest.mark.parametrize("name,block", [
    ("light", LIGHT), ("dark", DARK_MEDIA), ("print", PRINT_BASE),
])
def test_neutral_roles_have_no_warm_cast(name, block):
    for role in NEUTRAL:
        r, _, b = _rgb(block[role])
        assert r - b <= 3, f"{name} {role} {block[role]} is warm (red exceeds blue by {r - b})"


def _floor_cases():
    cases = []
    for fg in ("--jm-text", "--jm-muted"):
        for ground in ("--jm-bg", "--jm-surface"):
            cases.append(("light", LIGHT, OLD_LIGHT, fg, ground))
            cases.append(("dark", DARK_MEDIA, OLD_DARK, fg, ground))
        cases.append(("print", PRINT_BASE, OLD_PRINT, fg, "--jm-bg"))
    cases.append(("light", LIGHT, OLD_LIGHT, "--jm-border", "--jm-surface"))
    cases.append(("print", PRINT_BASE, OLD_PRINT, "--jm-border", "--jm-bg"))
    return cases


@pytest.mark.parametrize("name,block,old,fg,ground", _floor_cases())
def test_contrast_at_least_the_old_palette(name, block, old, fg, ground):
    new = contrast(block[fg], block[ground])
    was = contrast(old[fg], old[ground])
    assert new >= was, f"{name} {fg} on {ground}: {new:.4f} < {was:.4f}"


def test_old_palette_would_fail_the_white_and_neutral_checks():
    # Self-check that the assertions above can fail.
    assert OLD_LIGHT["--jm-bg"] != "#ffffff"
    r, _, b = _rgb(OLD_LIGHT["--jm-text"])
    assert r - b > 3
