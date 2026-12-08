"""Open Graph / Twitter cards for esobuild.com pages: 1200x630 palette PNGs.

The cards use the site's light theme. A band of the page's artwork runs across
the top, faded into the white surface, as on the site's trial tiles. Below it,
on plain white, the page's own facts are set left-aligned in Inter. Nothing is
drawn over the art. Every text colour is a site token (templates/base.html), so
contrast is the site's.

Cards by page:
    build        skill lines, role and class, masteries (when seen), trial › boss,
                 sets and mythic, the model player's metric, handle and popularity
    aggregated   the same, with the trials the build was seen in instead of a boss
    trial        trial name, build and boss counts, the encounters, and the
                 most common DPS build with the bosses it leads on
    home, top_builds, finder, about, updates, site
                 title, the counts as numerals, one line about the page

page_generator builds a plain dict per card (shapes in the render_* docstrings)
and calls render_card(). Card text is ellipsized to fit. When the content is too
tall, optional rows are dropped (never painted into the footer). The returned
CardResult records each text box, so tests can check the margins.

Output depends only on the input dict, the bundled fonts (fonts/, Inter 4.1,
SIL OFL 1.1, see fonts/LICENSE.txt), the art file and the Pillow build. There is
no network, system font or clock. Pillow with libraqm (kerning, ligatures) and
without it set text a little differently, so a card is byte-stable per
environment, not across environments. CARD_STYLE is part of every card's file
name. Bump it when the design changes, so shared links get the new picture
instead of a cached old one.
"""

from __future__ import annotations

import functools
import os
from pathlib import Path
from typing import Callable, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

CARD_STYLE = "c1"

FONTS_DIR = Path(__file__).parent / "fonts"

# --------------------------------------------------------------------------- canvas

W, H = 1200, 630
MARGIN = 56                     # safe margin on every side (X crops the card to ~2:1)
LEFT, RIGHT = MARGIN, W - MARGIN
BOTTOM = H - MARGIN             # no text below this line
CONTENT_W = RIGHT - LEFT        # 1088
BAR_H = 6                       # brand rule along the top edge, as in the site header

FOOT_LH = 30
FOOT_GAP = 20                   # least space between the content and the footer
CONTENT_END = BOTTOM - FOOT_LH - FOOT_GAP     # 524: content ends at or above this
BAND_GAP = 14                   # band to first text row

# The art band takes the room the content leaves, so every card's text ends the
# same distance above the footer (a card with no footer line, the site card,
# runs its text down to the safe margin instead). It snaps to BAND_STEP (cards
# share cached bands) between BAND_MIN and BAND_MAX; the cap is above what any
# card leaves, and only stops a card with next to no text being all art.
# Without usable art it is a header strip.
BAND_MIN, BAND_MAX, BAND_STEP = 128, 400, 8
NO_ART_BAND = 112

# --------------------------------------------------------------------------- tokens


def _hex(s: str) -> Tuple[int, int, int]:
    s = s.lstrip("#")
    return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


SURFACE = _hex("#ffffff")
BG = _hex("#f4f5f7")
BORDER = _hex("#dfe3e8")
HEADING = _hex("#111418")
TEXT = _hex("#1f242c")
MUTED = _hex("#59616c")
LINK = _hex("#0d6f45")
MYTHIC = _hex("#a3480a")
BRAND = _hex("#11998e")


def _mix(fg, bg, a: float) -> Tuple[int, int, int]:
    return tuple(round(b + (f - b) * a) for f, b in zip(fg, bg))  # type: ignore[return-value]


MYTHIC_BORDER = _mix(MYTHIC, SURFACE, 0.45)    # the site's rgba(163, 72, 10, .45) on white

# Fixed palette for everything that is not art: the solids, then a 12-step
# anti-aliasing ramp over white per text colour (the last step is the token).
_RAMP_STEPS = 12
TEXT_COLOURS = (HEADING, TEXT, MUTED, LINK, MYTHIC)
_UI_COLOURS: List[Tuple[int, int, int]] = [SURFACE, BG, BORDER, BRAND, MYTHIC_BORDER]
for _c in TEXT_COLOURS:
    _UI_COLOURS += [_mix(_c, SURFACE, k / _RAMP_STEPS) for k in range(1, _RAMP_STEPS + 1)]
UI_N = len(_UI_COLOURS)         # 65
_UI_PAL_FLAT = [v for c in _UI_COLOURS for v in c]
_UI_PAL_IMG = Image.new("P", (1, 1))
_UI_PAL_IMG.putpalette(_UI_PAL_FLAT + list(SURFACE) * (256 - UI_N))   # padding never wins a match

# --------------------------------------------------------------------------- fonts

LAYOUT = ImageFont.Layout.RAQM if features.check("raqm") else ImageFont.Layout.BASIC


@functools.lru_cache(maxsize=None)
def _font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS_DIR / f"Inter-{weight}.ttf"), size, layout_engine=LAYOUT)


@functools.lru_cache(maxsize=1)
def _notdef_mask() -> bytes:
    return bytes(_font("Regular", 40).getmask("\U0010fffd"))


@functools.lru_cache(maxsize=8192)
def _has_glyph(ch: str) -> bool:
    if ch.isspace():
        return True
    return bytes(_font("Regular", 40).getmask(ch)) != _notdef_mask()


def renderable(text: Optional[str]) -> bool:
    """True when Inter has a glyph for every character (no tofu boxes)."""
    return bool(text) and all(_has_glyph(ch) for ch in text)


class Style(NamedTuple):
    weight: str
    size: int
    color: Tuple[int, int, int]
    dotted: bool = False        # the site's "assumed skill line" underline


def typo(s: Optional[str]) -> str:
    """Display form of game names: a typographic apostrophe. Not for @handles."""
    return (s or "").replace("'", "’")


def plural(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def _ambiguous(items: Sequence[str]) -> bool:
    """A name with ' and ' in it ('Jynorah and Skorkhif') would read as two items."""
    return any(" and " in i for i in items)


def join_and(items: Sequence[str]) -> str:
    """'a, b and c'; 'a · b · c' when a name has its own 'and'."""
    items = list(items)
    if len(items) < 2:
        return "".join(items)
    if _ambiguous(items):
        return " · ".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


# --------------------------------------------------------------------------- art band

# Most trial pictures carry a translucent crest watermark over their left side
# (x < 570 of 1200). Their band is cut from the clean part to the right of it.
CREST_X = 570

# Per picture (file name): vertical position of the band window (0 top, 1 bottom)
# and the left edge of the usable area, in 1200-wide pixels.
ART_SPECS = {
    "aetherianarchive.png": (0.40, CREST_X),
    "asylumsanctorium.png": (0.30, CREST_X),
    "cloudrest.png": (0.22, CREST_X),
    "dreadsail_reef.png": (0.32, CREST_X),
    "hallsoffabrication.png": (0.36, CREST_X),
    "helracitadel.png": (0.52, CREST_X),
    "kynesaegis.png": (0.42, CREST_X),
    "lucentcitadel.png": (0.30, CREST_X),
    "maw_of_lorkaj.png": (0.48, CREST_X),
    "ossein_cage.png": (0.36, CREST_X),
    "rockgrove.png": (0.34, CREST_X),
    "sanctum_ophidia.png": (0.40, CREST_X),
    "sanitysedge.png": (0.32, CREST_X),
    "sunspire.png": (0.30, 0),
    "top-builds.png": (0.36, 0),
    "site_banner_characterload1200x250.png": (0.28, 0),
    "about_banner.png": (0.18, 0),
}
_DEFAULT_SPEC = (0.5, 0)

_WASH = 0.08            # pull the art 8% towards the surface
_FADE_FROM = 0.40       # share of the band at full strength before the fade
# Size: the art band is most of a card's bytes, and an update has ~650 cards.
# 96 colours, dithered, after a slight blur, look the same as a full palette at
# ~80 KB a card on average (191 colours: ~100 KB; undithered: posterised skies).
ART_COLOURS = 96
_SOFTEN = 0.8           # Gaussian radius, px
COMPRESS_LEVEL = 9      # ~4% smaller than 6 for ~8 ms a card


@functools.lru_cache(maxsize=32)
def _art_rgb(path: str) -> Optional[Image.Image]:
    """The picture as opaque RGB at its own size. Alpha is ignored: the
    1200x630 social-backgrounds carry a flat 30% alpha."""
    try:
        with Image.open(path) as im:
            im.load()
            rgb = im.convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    if rgb.width < 200 or rgb.height < 100:
        return None
    return rgb


def _window(src: Image.Image, x0_1200: int, out_w: int, out_h: int, focal: float) -> Image.Image:
    """The out_w x out_h region of src right of x0, at the focal height, resampled."""
    x0 = round(x0_1200 * src.width / W)
    sw = src.width - x0
    sh = sw * out_h / out_w
    if sh > src.height:                     # too short for this aspect: narrow the window
        sh = src.height
        sw = sh * out_w / out_h
        x0 = x0 + (src.width - x0 - sw) / 2
    top = (src.height - sh) * min(1.0, max(0.0, focal))
    return src.resize((out_w, out_h), Image.Resampling.LANCZOS, box=(x0, top, x0 + sw, top + sh))


def _fade_mask(height: int) -> Image.Image:
    solid = height * _FADE_FROM
    end = height - 1
    col = []
    for y in range(height):
        t = min(1.0, max(0.0, (y + 0.5 - solid) / (end - solid)))
        col.append(round(255 * (1 - t * t * (3 - 2 * t)) * (1 - _WASH)))
    m = Image.new("L", (1, height))
    m.putdata(col)
    return m


def _band_rgb(art: Sequence[str], height: int) -> Optional[Image.Image]:
    """The art for rows BAR_H..height, before fading, or None without usable art.
    Several pictures make a strip of equal slices with 4px white gaps."""
    h = height - BAR_H
    pics = [(p, _art_rgb(p)) for p in art]
    pics = [(p, im) for p, im in pics if im is not None]
    if not pics:
        return None
    if len(pics) == 1:
        p, im = pics[0]
        focal, x0 = ART_SPECS.get(os.path.basename(p), _DEFAULT_SPEC)
        return _window(im, x0, W, h, focal)
    gap = 4
    n = len(pics)
    out = Image.new("RGB", (W, h), SURFACE)
    x = 0
    for i, (p, im) in enumerate(pics):
        w = (W - x - gap * (n - 1 - i)) // (n - i)     # the gaps still to come; x has the rest
        focal, x0 = ART_SPECS.get(os.path.basename(p), _DEFAULT_SPEC)
        out.paste(_window(im, x0, w, h, focal), (x, 0))
        x += w + gap
    return out


_ART_OFFSET = bytes(min(255, i + UI_N) for i in range(256))   # art indices follow the UI's


@functools.lru_cache(maxsize=128)
def _band(art: Tuple[str, ...], height: int) -> Optional[Tuple[bytes, List[int]]]:
    """(palette indices of rows BAR_H..height, art palette) for the faded band.

    The palette is a median cut of the faded band itself, so the fade rows get
    their share of entries, and the band is mapped onto it with Floyd-Steinberg
    dithering, which hides the steps a dark picture would show fading to white."""
    rgb = _band_rgb(art, height)
    if rgb is None:
        return None
    h = rgb.height
    mask = _fade_mask(h).resize(rgb.size, Image.Resampling.NEAREST)
    faded = Image.composite(rgb, Image.new("RGB", rgb.size, SURFACE), mask)
    if _SOFTEN:
        faded = faded.filter(ImageFilter.GaussianBlur(_SOFTEN))
    n = ART_COLOURS - 1
    pal = (faded.resize((W // 2, max(1, h // 2)), Image.Resampling.BOX)
           .quantize(n, method=Image.Quantize.MEDIANCUT).getpalette() or [])[: n * 3]
    pal += list(SURFACE)                    # exact white for the last rows of the fade
    pal += pal[:3] * (ART_COLOURS - len(pal) // 3)
    pimg = Image.new("P", (1, 1))
    pimg.putpalette(pal)
    q = faded.quantize(palette=pimg, dither=Image.Dither.FLOYDSTEINBERG)
    data = q.tobytes().translate(_ART_OFFSET)
    # The fade ends in pure white; the bottom rows are set to the surface exactly
    # so the band meets the page without a seam.
    clear = 3
    white = bytes([UI_N + n])
    data = data[: (h - clear) * W] + white * (clear * W)
    return data, pal


# --------------------------------------------------------------------------- text setting


# Words that cannot end a shortened line: "subclassed with…", "A, B and…"
_DANGLING = {"and", "or", "with", "of", "the", "for", "in", "on", "by", "to", "a", "an", "from"}
_TAIL = " ,·/›-–"           # separators stripped before the ellipsis


def _dangles(text: str) -> bool:
    """True when text, shortened here, would end on a joining word or nothing."""
    ws = text.rstrip(_TAIL).split()
    return not ws or ws[-1].lower() in _DANGLING


def ellipsize(text: str, f: ImageFont.FreeTypeFont, max_w: float) -> str:
    """text, or as many whole words as fit and an ellipsis, never ending on a
    joining word or a separator; failing that, cut inside a word."""
    if f.getlength(text) <= max_w:
        return text
    words = text.split(" ")
    while len(words) > 1:
        words.pop()
        kept = list(words)
        while len(kept) > 1 and _dangles(kept[-1]):
            kept.pop()
        if _dangles(kept[-1]):          # only a joining word is left: "The…"
            continue
        t = " ".join(kept).rstrip(_TAIL) + "…"
        if f.getlength(t) <= max_w:
            return t
    # inside a word: the longest head that fits and does not end on what reads
    # as a joining word or a separator ("from…", "from to…" cut from "top", "top-…")
    for n in range(len(text) - 1, 0, -1):
        head = text[:n].rstrip(_TAIL)
        if head and not _dangles(head) and f.getlength(head + "…") <= max_w:
            return head + "…"
    return "…"


class Piece(NamedTuple):
    """An unbreakable chunk of a line and the style of the space before it."""
    runs: tuple
    join: Style


class Row(NamedTuple):
    height: int
    paint: Callable[[float], None]      # paint(top_y)
    width: float = 0
    optional: int = 0                   # 0 = always kept; higher numbers are dropped first


class TextBox(NamedTuple):
    box: Tuple[int, int, int, int]
    color: Tuple[int, int, int]
    text: str


class Setter:
    """The UI layer of a card and a record of every text box drawn on it."""

    def __init__(self) -> None:
        self.ui = Image.new("RGB", (W, H), SURFACE)
        self.draw = ImageDraw.Draw(self.ui)
        self.texts: List[TextBox] = []

    @staticmethod
    def font(st: Style) -> ImageFont.FreeTypeFont:
        return _font(st.weight, st.size)

    def width(self, runs: Iterable) -> float:
        return sum(self.font(st).getlength(t) for t, st in runs)

    def draw_runs(self, x: float, baseline: float, runs: Sequence) -> float:
        for text, st in runs:
            f = self.font(st)
            w = f.getlength(text)
            if text.strip():
                self.draw.text((x, baseline), text, font=f, fill=st.color, anchor="ls")
                bb = self.draw.textbbox((x, baseline), text, font=f, anchor="ls")
                self.texts.append(TextBox(tuple(int(round(v)) for v in bb), st.color, text))
            if st.dotted:
                self._dots(x, baseline, w, text, st)
            x += w
        return x

    def _dots(self, x: float, baseline: float, w: float, text: str, st: Style) -> None:
        """The dotted underline, skipping ink as the site's does: no dot within
        ~3px of a descender (p, y, g)."""
        t = max(2, round(st.size / 18))
        y = round(baseline + st.size * 0.14)
        clear = 3
        left = int(x) - 1
        ink = Image.new("L", (int(w) + 4, st.size * 2))
        top = baseline - st.size                   # ink image row 0
        ImageDraw.Draw(ink).text((x - left, baseline - top), text, font=self.font(st), fill=255, anchor="ls")
        ink = ink.filter(ImageFilter.MaxFilter(2 * clear + 1))
        xx = round(x)
        while xx + t <= x + w:
            near = ink.crop((xx - left, y - top, xx - left + t, y - top + t))
            if near.getbbox() is None:
                self.draw.rectangle((xx, y, xx + t - 1, y + t - 1), fill=st.color)
            xx += 2 * t

    # -- rows ------------------------------------------------------------------

    def row(self, runs: Sequence, lh: int, x: float = LEFT, align: str = "left",
            optional: int = 0) -> Row:
        asc = desc = 0
        for _, st in runs:
            a, d = self.font(st).getmetrics()
            asc, desc = max(asc, a), max(desc, d)
        base_off = (lh - (asc + desc)) / 2 + asc
        w = self.width(runs)

        def paint(y: float) -> None:
            self.draw_runs(x if align == "left" else x - w, round(y + base_off), runs)

        return Row(lh, paint, w, optional)

    def fit(self, text: str, weight: str, sizes: Sequence[int], color, max_w: float) -> list:
        """One line at the largest size that fits, else the smallest size ellipsized."""
        for size in sizes:
            st = Style(weight, size, color)
            if self.font(st).getlength(text) <= max_w:
                return [(text, st)]
        st = Style(weight, sizes[-1], color)
        return [(ellipsize(text, self.font(st), max_w), st)]

    def fit_list(self, prefix: str, items: Sequence[str], suffix_more: Callable[[int], str],
                 st: Style, max_w: float) -> str:
        """'prefix a, b and c', or 'prefix a, b and 2 more': the longest that fits."""
        f = self.font(st)
        for k in range(len(items), 0, -1):
            shown = list(items[:k])
            # judged on the names shown: one cut from the label cannot confuse it
            sep, last = (" · ", " · ") if _ambiguous(shown) else (", ", " and ")
            t = prefix + (join_and(shown) if k == len(items)
                          else sep.join(shown) + last + suffix_more(len(items) - k))
            if f.getlength(t) <= max_w:
                return t
        return ellipsize(prefix + join_and(items), f, max_w)

    # -- wrapping ------------------------------------------------------------------

    @staticmethod
    def join(pieces: Sequence[Piece]) -> list:
        out: list = []
        for i, p in enumerate(pieces):
            if i:
                out.append((" ", p.join))
            out.extend(p.runs)
        return out

    def wrap(self, pieces: Sequence[Piece], max_w: float, max_lines: int) -> Optional[list]:
        """Balanced wrap into at most max_lines lines, or None if it cannot fit."""
        if not pieces:
            return None
        if self.width(self.join(pieces)) <= max_w:
            return [self.join(pieces)]
        if max_lines < 2:
            return None
        best = None
        for b in range(1, len(pieces)):
            l1 = self.join(pieces[:b])
            w1 = self.width(l1)
            if w1 > max_w:
                break
            rest = self.wrap(pieces[b:], max_w, max_lines - 1)
            if rest is None:
                continue
            cand = [l1] + rest
            key = (len(cand), max(self.width(c) for c in cand), -w1)
            if best is None or key < best[0]:
                best = (key, cand)
        return best[1] if best else None

    def wrap_ellipsized(self, pieces: Sequence[Piece], max_w: float, max_lines: int) -> list:
        """Greedy fill; the last line ends in an ellipsis. Never wider than max_w."""
        lines: list = []
        i = 0
        while i < len(pieces) and len(lines) < max_lines - 1:
            j = i + 1
            while j < len(pieces) and self.width(self.join(pieces[i:j + 1])) <= max_w:
                j += 1
            line = self.join(pieces[i:j])
            if self.width(line) > max_w:            # one piece wider than the line
                text = "".join(t for t, _ in line)
                st = line[0][1]
                line = [(ellipsize(text, self.font(st), max_w), st)]
            lines.append(line)
            i = j
        last = list(pieces[i:])
        if not last:
            return lines

        def text_of(piece) -> str:
            return "".join(t for t, _ in piece.runs)

        while last:
            runs = self.join(last)
            if i + len(last) < len(pieces) or self.width(runs) > max_w:
                shown = list(last)      # never end on "of…", "and…" (as ellipsize)
                while len(shown) > 1 and _dangles(text_of(shown[-1])):
                    shown.pop()
                if _dangles(text_of(shown[-1])):
                    break               # only a joining word or a separator would show
                runs = self.join(shown)
                while len(runs) > 1 and not runs[-1][0].rstrip(_TAIL):
                    runs = runs[:-1]    # a trailing run of separators only (" ·")
                runs = runs[:-1] + [(runs[-1][0].rstrip(_TAIL) + "…", runs[-1][1])]
            if self.width(runs) <= max_w:
                lines.append(runs)
                return lines
            if len(last) == 1:
                break
            last.pop()
        # no run of whole pieces fits: cut what is left in words, as ellipsize does
        st = pieces[i].runs[0][1]
        rest = "".join(t for t, _ in self.join(list(pieces[i:])))
        lines.append([(ellipsize(rest, self.font(st), max_w), st)])
        return lines

    def title(self, piece_sets: Sequence[Callable[[int], list]], one_line: Sequence[int],
              two_line: Sequence[int], lh_ratio: float = 1.1) -> List[Row]:
        """The largest size that fits on one line; else the largest on two lines,
        trying each piece set in turn (whole skill lines first, then words); else
        two lines ellipsized at the smallest size."""
        def rows(lines, size):
            return [self.row(ln, round(size * lh_ratio)) for ln in lines]

        for size in one_line:
            lines = self.wrap(piece_sets[0](size), CONTENT_W, 1)
            if lines:
                return rows(lines, size)
        for make in piece_sets:
            for size in two_line:
                lines = self.wrap(make(size), CONTENT_W, 2)
                if lines:
                    return rows(lines, size)
        size = two_line[-1]
        return rows(self.wrap_ellipsized(piece_sets[-1](size), CONTENT_W, 2), size)

    def paragraph(self, text: str, st: Style, lh: int, max_lines: int, optional: int = 0) -> List[Row]:
        pieces = words(text, st)
        if not pieces:
            return []
        lines = self.wrap(pieces, CONTENT_W, max_lines) or self.wrap_ellipsized(pieces, CONTENT_W, max_lines)
        return [self.row(ln, lh, optional=optional) for ln in lines]


def words(text: str, st: Style) -> List[Piece]:
    return [Piece(((w, st),), st) for w in (text or "").split()]


def gap(h: int, optional: int = 0) -> Row:
    return Row(h, lambda y: None, 0, optional)


def rule(s: Setter, before: int, after: int, optional: int = 0) -> Row:
    def paint(y: float) -> None:
        yy = round(y + before)
        s.draw.rectangle((LEFT, yy, RIGHT - 1, yy + 1), fill=BORDER)
    return Row(before + 2 + after, paint, 0, optional)


def columns(left: Sequence[Row], right: Sequence[Row]) -> Row:
    def paint(y: float) -> None:
        for col in (left, right):
            yy = y
            for r in col:
                r.paint(yy)
                yy += r.height
    return Row(max(sum(r.height for r in left), sum(r.height for r in right)), paint)


def stats_row(s: Setter, stats: Sequence[Tuple[int, str]], optional: int = 0) -> Optional[Row]:
    """Counts as numerals with a word after each: '617 builds   14 trials'."""
    stats = [(n, label) for n, label in stats if n is not None and label]
    if not stats:
        return None
    num, lab = Style("Bold", 60, HEADING), Style("SemiBold", 30, MUTED)
    runs: list = []
    for i, (n, label) in enumerate(stats):
        if i:
            runs.append(("    ", lab))
        runs += [(f"{n:,}", num), (" " + label, lab)]
    if s.width(runs) > CONTENT_W:
        num, lab = Style("Bold", 48, HEADING), Style("SemiBold", 26, MUTED)
        runs = [(t, num if st.weight == "Bold" else lab) for t, st in runs]
    while s.width(runs) > CONTENT_W and len(runs) > 3:
        runs = runs[:-3]
    return s.row(runs, 72, optional=optional)


# --------------------------------------------------------------------------- composition


class CardResult(NamedTuple):
    image: Image.Image
    band_h: int
    has_art: bool
    texts: List[TextBox]
    dropped: int            # optional rows left out for want of room
    content_end: int = 0    # the card's text ends at or above this line


def _footer(s: Setter, update_label: str, domain: bool = True) -> None:
    y = BOTTOM - FOOT_LH
    if domain:
        s.row([("esobuild.com", Style("SemiBold", 24, MUTED))], FOOT_LH).paint(y)
    if update_label:
        st = Style("Medium", 24, MUTED)
        s.row([(ellipsize(update_label, s.font(st), 400), st)], FOOT_LH, x=RIGHT, align="right").paint(y)


def _art_list(card: dict) -> Tuple[str, ...]:
    art = card.get("art")
    if not art:
        return ()
    if isinstance(art, (str, os.PathLike)):
        art = [art]
    return tuple(str(a) for a in art if a)


def _room(rows: Sequence[Row], end: int = CONTENT_END) -> int:
    """Height left for the band above these rows, which end at end."""
    return end - BAND_GAP - sum(r.height for r in rows)


def _compose(s: Setter, card: dict, rows: List[Row], out_path: Optional[str],
             brand_in_title: bool = False) -> CardResult:
    """brand_in_title: the title names the site, so the header strip and the
    footer leave it out rather than repeat it."""
    art = _art_list(card)
    has_art = any(_art_rgb(a) is not None for a in art)
    least = BAND_MIN if has_art else NO_ART_BAND
    label = str(card.get("update_label") or "")
    # no footer line (the site card: brand in the title, no update) leaves
    # nothing to keep clear of, so the text runs down to the safe margin
    end = BOTTOM if brand_in_title and not label else CONTENT_END

    dropped = 0
    while _room(rows, end) < least and any(r.optional for r in rows):
        worst = max(r.optional for r in rows)
        # drop the most optional group whole (a group's rows only make sense together)
        dropped += sum(1 for r in rows if r.optional == worst)
        rows = [r for r in rows if r.optional != worst]
    while rows and _room(rows, end) < least:
        rows = rows[:-1]            # last resort: never paint into the footer
        dropped += 1
    band_h = min(BAND_MAX, _room(rows, end) // BAND_STEP * BAND_STEP) if has_art else NO_ART_BAND

    s.draw.rectangle((0, 0, W - 1, BAR_H - 1), fill=BRAND)
    band = _band(art, band_h) if has_art else None
    if band is None:
        s.draw.rectangle((0, BAR_H, W - 1, band_h - 1), fill=BG)
        s.draw.rectangle((0, band_h - 2, W - 1, band_h - 1), fill=BORDER)
        if not brand_in_title:
            st = Style("SemiBold", 30, HEADING)
            asc, desc = s.font(st).getmetrics()
            base = BAR_H + (band_h - BAR_H - 2 - asc - desc) / 2 + asc
            s.draw.text((LEFT, round(base)), "ESOBuild.com", font=s.font(st), fill=HEADING, anchor="ls")

    y = band_h + BAND_GAP
    for r in rows:
        r.paint(y)
        y += r.height
    _footer(s, label, domain=not brand_in_title)

    def ui(y0: int, y1: int) -> bytes:
        return s.ui.crop((0, y0, W, y1)).quantize(palette=_UI_PAL_IMG, dither=Image.Dither.NONE).tobytes()

    if band is None:
        data, pal = ui(0, H), _UI_PAL_FLAT
    else:
        data, pal = ui(0, BAR_H) + band[0] + ui(band_h, H), _UI_PAL_FLAT + band[1]
    img = Image.frombytes("P", (W, H), data)
    img.putpalette(pal)
    if out_path:
        tmp = f"{out_path}.tmp"
        img.save(tmp, "PNG", compress_level=COMPRESS_LEVEL)
        os.replace(tmp, out_path)
    return CardResult(img, band_h, band is not None, s.texts, dropped, end)


# --------------------------------------------------------------------------- build card


def _title_pieces(lines: Sequence[dict], whole_lines: bool) -> Callable[[int], list]:
    """Title pieces at a size: one per skill line (the preferred breaks), or one
    per word. Assumed (padded) lines are muted and dotted, as on the site."""
    def make(size: int) -> list:
        sep = Style("Bold", size, HEADING)
        pieces: list = []
        for i, ln in enumerate(lines):
            st = Style("Bold", size, MUTED, dotted=True) if ln.get("padded") else sep
            ws = typo(ln.get("name")).split() or ["?"]
            tail = [(" /", sep)] if i < len(lines) - 1 else []
            if whole_lines:
                pieces.append(Piece(tuple([(" ".join(ws), st)] + tail), sep))
            else:
                for j, w in enumerate(ws):
                    pieces.append(Piece(tuple([(w, st)] + (tail if j == len(ws) - 1 else [])),
                                        st if j else sep))
        return pieces
    return make


def _set_rows(s: Setter, card: dict, col_w: float) -> List[Row]:
    sets = [typo(x) for x in (card.get("sets") or []) if x][:2]
    mythic = card.get("mythic") or None
    mname = typo(mythic.get("name")) if mythic and mythic.get("name") else ""
    lh = 42
    tag_st = Style("SemiBold", 22, MYTHIC)
    tag_w = s.font(tag_st).getlength("Mythic") + 20
    size = 26
    for sz in (30, 28, 26):     # one size for the list: the largest at which it all fits
        f = _font("Medium", sz)
        if all(f.getlength(n) <= col_w for n in sets) and \
                (not mname or f.getlength(mname) + 14 + tag_w <= col_w):
            size = sz
            break
    rows = []
    for name in sets:
        st = Style("Medium", size, LINK)
        rows.append(s.row([(ellipsize(name, s.font(st), col_w), st)], lh))
    if mname:
        rows.append(_mythic_row(s, mythic, mname, size, lh, col_w, tag_st, tag_w))
    elif not sets:
        rows.append(s.row([("Sets not recorded", Style("Regular", 26, MUTED))], lh))
    return rows


def _mythic_row(s: Setter, mythic: dict, mname: str, size: int, lh: int, col_w: float,
                tag_st: Style, tag_w: float) -> Row:
    st = Style("Medium", size, MYTHIC)
    name = ellipsize(mname, s.font(st), col_w - 14 - tag_w)
    worn = ""
    if mythic.get("worn_by") is not None and mythic.get("total"):
        worn = f"worn by {mythic['worn_by']} of {mythic['total']}"
    worn_st = Style("Regular", 24, MUTED)
    asc, desc = s.font(st).getmetrics()
    base_off = (lh - (asc + desc)) / 2 + asc
    cap = 0.727                         # Inter's cap height / em

    def paint(y: float) -> None:
        base = round(y + base_off)
        x = s.draw_runs(LEFT, base, [(name, st)]) + 14
        mid = base - size * cap / 2
        box = (round(x), round(mid - 16), round(x + tag_w), round(mid + 16))
        s.draw.rounded_rectangle(box, radius=5, outline=MYTHIC_BORDER, width=2)
        s.draw_runs(x + 10, round(mid + tag_st.size * cap / 2), [("Mythic", tag_st)])
        if worn and box[2] + 14 + s.font(worn_st).getlength(worn) <= LEFT + col_w:
            s.draw_runs(box[2] + 14, base, [(worn, worn_st)])

    return Row(lh, paint)


STATS_W = 360       # the model player's column, reserved so the sets never run into it


def render_build(card: dict, out_path: Optional[str] = None) -> CardResult:
    """A build page (kind 'build') or a Top Builds build page (kind 'aggregated').

    card: lines [{name, padded}], role, class_text, masteries [names] (optional,
    only those seen), where ('Trial › Boss'; build),
    trials [names] (aggregated), sets [names], mythic {name, worn_by, total} or
    None, metric ('142.7K'), metric_unit ('DPS'), player ('@handle' or a name),
    players (int), reports (int), update_label, art (path)."""
    s = Setter()
    lines = [ln for ln in (card.get("lines") or []) if ln and ln.get("name")] or [{"name": "Unknown build"}]
    role = (card.get("role") or "").strip()
    cls = (card.get("class_text") or "").strip()
    who = " · ".join(x for x in (role, typo(cls)) if x)
    rows: List[Row] = [gap(6)]
    if who:
        rows.append(s.row(s.fit(who, "SemiBold", (28, 26, 24), MUTED, CONTENT_W), 38))
    masteries = [typo(m) for m in (card.get("masteries") or []) if m]
    if masteries:       # the class line's detail, kept ahead of the divider
        st = Style("Medium", 24, MUTED)
        text = s.fit_list("Masteries: ", masteries, lambda k: f"{k} more", st, CONTENT_W)
        rows.append(s.row([(text, st)], 32, optional=1))
    if card.get("kind") == "aggregated":
        trials = [typo(t) for t in (card.get("trials") or []) if t]
        if trials:
            st = Style("SemiBold", 30, TEXT)
            text = s.fit_list("Top Builds · ", trials, lambda k: plural(k, "more trial"), st, CONTENT_W)
            rows.append(s.row([(text, st)], 40))
    else:
        where = typo(card.get("where") or "")
        if where:
            rows.append(s.row(s.fit(where, "SemiBold", (30, 28, 26), TEXT, CONTENT_W), 40))
    if masteries:
        # same place as below when there is room; a two-line title leaves none,
        # so the hairline goes first and its top margin stays as the gap
        rows += [gap(14), rule(s, 0, 16, optional=2)]
    else:
        rows.append(rule(s, 14, 16, optional=1))

    right: List[Row] = []
    metric = (card.get("metric") or "").strip()
    unit = (card.get("metric_unit") or "").strip()
    if metric:
        runs = [(metric, Style("Bold", 56, HEADING))]
        if unit:
            runs.append((" " + unit, Style("SemiBold", 30, MUTED)))
        # 54 (not the 68 the font asks for) puts the last stats line on the
        # baseline of the third set row, so the two columns end together
        right.append(s.row(runs, 54, x=RIGHT, align="right"))
    player = (card.get("player") or "").strip()
    if player and renderable(player):
        right.append(s.row(s.fit(player, "SemiBold", (28, 26, 24), TEXT, STATS_W), 36, x=RIGHT, align="right"))
    pop = []
    if card.get("players"):
        pop.append(plural(int(card["players"]), "player"))
    if card.get("reports"):
        pop.append(plural(int(card["reports"]), "report"))
    if pop:
        st = Style("Medium", 26, MUTED)
        right.append(s.row([(ellipsize(" · ".join(pop), s.font(st), STATS_W), st)], 34,
                           x=RIGHT, align="right"))
    left = _set_rows(s, card, CONTENT_W - STATS_W - 40)
    rows.append(columns(left, right))

    pieces = [_title_pieces(lines, True), _title_pieces(lines, False)]
    sizes = (58, 56, 54, 52, 50, 48)
    title = s.title(pieces, one_line=(64, 60, 56), two_line=sizes)
    if masteries:
        # the masteries line is the class line's detail and the alt names it, so
        # a two-line title gives up a size step before the card drops it
        kept = [r for r in rows if r.optional < 2]
        while len(sizes) > 1 and _room(title + kept) < BAND_MIN:
            sizes = sizes[1:]
            title = s.title(pieces, one_line=(64, 60, 56), two_line=sizes)
    return _compose(s, card, title + rows, out_path)


# --------------------------------------------------------------------------- trial card


def _trim_tails(lines: Sequence[list]) -> List[list]:
    """Drop the separator a wrapped list leaves at a line's end ('Tortured Ranyu ·')."""
    out = []
    for ln in lines:
        ln = list(ln)
        while len(ln) > 1 and ln[-1][0].strip() in ("·", ",", "/"):
            ln.pop()
        out.append(ln)
    return out


def render_trial(card: dict, out_path: Optional[str] = None) -> CardResult:
    """A trial page.

    card: trial, builds (int), bosses [names in page order], trash (bool),
    top {role, name, sets [names], bosses [names], every (bool)} or None,
    update_label, art."""
    s = Setter()
    name = typo(card.get("trial") or "Trial")
    rows = s.title([lambda size: words(name, Style("Bold", size, HEADING))],
                   one_line=(72, 68, 64), two_line=(60, 56, 52))
    bosses = [typo(b) for b in (card.get("bosses") or []) if b]
    trash = bool(card.get("trash"))
    stat = stats_row(s, [(card.get("builds"), "builds" if card.get("builds") != 1 else "build"),
                         (len(bosses) or None, ("bosses" if len(bosses) != 1 else "boss")
                          + (" and trash" if trash else ""))])
    if stat:
        rows += [gap(4), stat]

    boss_rows: List[Row] = []
    boss_one_line: List[Row] = []
    if bosses:   # the site's boss row, in page order
        st, dot = Style("Medium", 28, TEXT), Style("Medium", 28, MUTED)
        order = bosses + (["Trash"] if trash else [])
        pieces = [Piece(tuple([(e, st)] + ([(" ·", dot)] if i < len(order) - 1 else [])), st)
                  for i, e in enumerate(order)]
        lines = s.wrap(pieces, CONTENT_W, 2) or s.wrap_ellipsized(pieces, CONTENT_W, 2)
        boss_rows = [s.row(ln, 38, optional=2) for ln in _trim_tails(lines)]
        boss_one_line = [s.row(ln, 38, optional=2) for ln in _trim_tails(
            s.wrap(pieces, CONTENT_W, 1) or s.wrap_ellipsized(pieces, CONTENT_W, 1))]
    head = rows
    rows = []

    top = card.get("top") or None
    if top and top.get("name"):
        role = (top.get("role") or "").strip()
        label_st = Style("SemiBold", 26, MUTED)
        lead = f"Most common {role + ' ' if role else ''}build "
        tb = [typo(b) for b in (top.get("bosses") or []) if b]
        if top.get("every") and len(tb) > 1:
            label = lead + "on every boss"
        elif tb:
            label = s.fit_list(lead + "on ", tb, lambda k: plural(k, "more boss", "more bosses"),
                               label_st, CONTENT_W)
        else:
            label = lead.strip()
        rows += [rule(s, 14, 14, optional=1),
                 s.row([(label, label_st)], 34),
                 s.row(s.fit(typo(top["name"]), "Bold", (36, 34, 32, 30), HEADING, CONTENT_W), 46)]
        sets = [typo(x) for x in (top.get("sets") or []) if x]
        if sets:
            rows.append(s.row(s.fit(", ".join(sets), "Medium", (28, 26), LINK, CONTENT_W), 38, optional=3))
    # Two lines of bosses only if everything fits with the smallest band; else one
    # line ending in an ellipsis (rows are dropped only after that).
    if len(boss_rows) > 1 and _room(head + boss_rows + rows) < BAND_MIN:
        boss_rows = boss_one_line
    return _compose(s, card, head + boss_rows + rows, out_path)


# --------------------------------------------------------------------------- site cards


def _site_card(card: dict, out_path: Optional[str], title: str, stats: Sequence[Tuple[Optional[int], str]],
               lede: str, brand_in_title: bool = False) -> CardResult:
    s = Setter()
    rows = s.title([lambda size: words(title, Style("Bold", size, HEADING))],
                   one_line=(76, 72, 68), two_line=(68, 64, 60, 56))
    stat = stats_row(s, stats)
    if stat:
        rows += [gap(6), stat]
    if lede:
        rows += [gap(8, optional=1)] + s.paragraph(lede, Style("Regular", 32, TEXT), 42, 2, optional=1)
    return _compose(s, card, rows, out_path, brand_in_title=brand_in_title)


def _int(v) -> Optional[int]:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


# Count words for the site cards' stats, singular and plural
COUNT_WORDS = {"builds": ("build", "builds"), "trials": ("trial", "trials"), "classes": ("class", "classes"),
               "roles": ("role", "roles"), "updates": ("update", "updates")}


def _counts(card: dict, *keys: str) -> List[Tuple[Optional[int], str]]:
    """[(n, 'builds'), ...] for the card's counts, the word singular for 1."""
    out = []
    for k in keys:
        n = _int(card.get(k))
        one, many = COUNT_WORDS[k]
        out.append((n, one if n == 1 else many))
    return out


def render_home(card: dict, out_path: Optional[str] = None) -> CardResult:
    """The update's home page. card: builds (int), trials (int), update_label, art."""
    return _site_card(card, out_path, "Top builds for Elder Scrolls Online trials",
                      _counts(card, "builds", "trials"),
                      "Sets, skill lines and the model player for every boss, "
                      "from top-scoring ESO Logs reports.")


def render_top_builds(card: dict, out_path: Optional[str] = None) -> CardResult:
    """The Top Builds page. card: builds (int), trials (int), scope ('from
    Sunspire to Ossein Cage': the trials the ranking draws on), update_label, art."""
    scope = typo(card.get("scope") or "")
    return _site_card(card, out_path, "Top Builds", _counts(card, "builds", "trials"),
                      f"The most common builds by role, {scope}." if scope
                      else "The most common builds by role.")


def render_finder(card: dict, out_path: Optional[str] = None) -> CardResult:
    """The Build Finder. card: builds, classes, roles (ints), update_label, art (list)."""
    return _site_card(card, out_path, "Build Finder", _counts(card, "builds", "classes", "roles"),
                      "Filter every top build by class and role, then open the build "
                      "or its ESO Logs report.")


def render_updates(card: dict, out_path: Optional[str] = None) -> CardResult:
    """The updates directory. card: updates (int), scope ('from Update 48 to
    Update 51'), update_label, art."""
    scope = typo(card.get("scope") or "")
    return _site_card(card, out_path, "Updates", _counts(card, "updates"),
                      f"Top trial builds for each game update, {scope}." if scope
                      else "Top trial builds for each game update.")


def render_about(card: dict, out_path: Optional[str] = None) -> CardResult:
    """The About page. card: update_label, art. The title names the site, so
    the footer leaves the domain out."""
    return _site_card(card, out_path, "About ESOBuild.com", [],
                      "Meta trial builds for Elder Scrolls Online, collected automatically "
                      "from the top-ranked ESO Logs reports.", brand_in_title=True)


def render_site(card: dict, out_path: Optional[str] = None) -> CardResult:
    """The site as a whole (the root router) and the fallback card.
    card: title (optional), update_label, art. With the default title (the
    site's name) the footer leaves the domain out."""
    title = str(card.get("title") or "ESOBuild.com")
    return _site_card(card, out_path, title, [],
                      "Top builds for Elder Scrolls Online trials, from top-scoring "
                      "ESO Logs reports.", brand_in_title=title.lower() == "esobuild.com")


RENDERERS = {
    "build": render_build,
    "aggregated": render_build,
    "trial": render_trial,
    "home": render_home,
    "top_builds": render_top_builds,
    "finder": render_finder,
    "about": render_about,
    "updates": render_updates,
    "site": render_site,
}


def render_card(card: dict, out_path: Optional[str] = None) -> CardResult:
    """Render one card (dispatching on card['kind']) and, given out_path, write it
    atomically. Raises KeyError for an unknown kind."""
    return RENDERERS[card["kind"]](card, out_path)


# --------------------------------------------------------------------------- checks


def _luminance(c) -> float:
    def ch(v: int) -> float:
        v = v / 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])


def contrast(a, b) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def audit(result: CardResult) -> dict:
    """Measured on the finished image: text boxes outside the safe area or over
    the art band, and the worst contrast between a text colour and the pixels
    around its box that are not text or rules."""
    img = result.image
    pal = img.getpalette() or []
    px = img.load()
    inks = {_mix(c, SURFACE, k / _RAMP_STEPS) for c in TEXT_COLOURS for k in range(1, _RAMP_STEPS + 1)}
    inks |= {BORDER, MYTHIC_BORDER}
    worst, art_px, outside = 99.0, 0, []
    for (x0, y0, x1, y1), color, text in result.texts:
        if x0 < LEFT - 1 or x1 > RIGHT + 1 or y0 < MARGIN or y1 > BOTTOM + 1:
            outside.append(text)
        behind = set()
        for y in range(max(0, y0 - 2), min(H, y1 + 2)):
            for x in range(max(0, x0 - 2), min(W, x1 + 2)):
                i = px[x, y]
                if i >= UI_N:
                    art_px += 1
                c = tuple(pal[i * 3:i * 3 + 3])
                if c not in inks:
                    behind.add(c)
        for bg in behind or {SURFACE}:
            worst = min(worst, contrast(color, bg))
    return {"min_contrast": round(worst, 2), "art_px_under_text": art_px, "text_outside_safe": outside}
