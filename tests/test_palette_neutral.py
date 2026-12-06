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


def _warm_roles(block):
    return [role for role in NEUTRAL if role in block
            and _rgb(block[role])[0] - _rgb(block[role])[2] > 3]


def test_the_checks_reject_the_old_palette():
    # Self-check: the same rules, run on the warm palette this replaced,
    # fail -- so a revert would be caught.
    assert OLD_LIGHT["--jm-bg"].lower() != "#ffffff"
    # #faf9f7 sits exactly at the 3-point line; the white check above is
    # what rejects the old page.
    assert set(_warm_roles(OLD_LIGHT)) == {"--jm-text", "--jm-muted", "--jm-border"}
    assert set(_warm_roles(OLD_DARK)) == {"--jm-text", "--jm-muted"}
    assert set(_warm_roles(OLD_PRINT)) == {"--jm-text", "--jm-muted", "--jm-border"}


# ---- a white surface on a white page needs an edge ----

TOOLKIT = ROOT / "toolkit"
SCREEN_HAIRLINE = "box-shadow: inset 0 0 0 1px var(--jm-border)"


def _rules(css):
    """(media prelude or '', selector, body) for every leaf rule, one
    level of @media nesting deep -- all the toolkit uses."""
    css = _strip_comments(css)
    out = []
    i = 0
    while i < len(css):
        brace = css.find("{", i)
        if brace < 0:
            break
        prelude = css[i:brace].strip()
        depth, j = 1, brace + 1
        while depth:
            depth += {"{": 1, "}": -1}.get(css[j], 0)
            j += 1
        inner = css[brace + 1 : j - 1]
        if prelude.startswith("@media"):
            out += [(prelude, sel, body) for _, sel, body in _rules(inner)]
        else:
            out.append(("", prelude, inner))
        i = j
    return out


def _all_toolkit_rules():
    files = [TOOLKIT / "base.css", TOOLKIT / "tooltip.css", *sorted((TOOLKIT / "components").glob("*.css"))]
    return [(f.name, media, sel, body) for f in files for media, sel, body in _rules(f.read_text(encoding="utf-8"))]


def _selectors(sel):
    return [s.strip() for s in sel.split(",")]


def test_every_surface_box_has_an_edge_on_screen():
    """The page and --jm-surface are both white in light mode, so a box
    filled with the surface disappears unless it has a border or the
    screen-only inset hairline."""
    rules = _all_toolkit_rules()
    hairlined = {s for _, media, sel, body in rules
                 if media == "@media screen" and SCREEN_HAIRLINE in body
                 for s in _selectors(sel)}
    missing = []
    for name, media, sel, body in rules:
        if "print" in media or not re.search(r"background(-color)?\s*:\s*var\(--jm-surface\)", body):
            continue
        if re.search(r"(^|[;\s])border(-width)?\s*:", body):
            continue
        if all(s in hairlined for s in _selectors(sel)):
            continue
        missing.append(f"{name}: {sel}")
    assert not missing, f"surface boxes with no edge on a white page: {missing}"


def test_inset_hairline_is_screen_only():
    # Print changes only in colour: the hairline must not reach paper.
    for name, media, sel, body in _all_toolkit_rules():
        if SCREEN_HAIRLINE in body:
            assert media == "@media screen", f"{name}: {sel} draws the hairline under {media or 'all media'}"
