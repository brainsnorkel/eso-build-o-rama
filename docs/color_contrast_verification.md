# Color contrast verification

These are the contrast ratios for every text/background and control/background pair
used by `templates/base.html` and the `page_styles` blocks. The site uses a light
theme. The dark palette from the first pass of the 2026 refresh (`#0f1217`,
`#38ef7d`) and the older palette (`#1a1a2e` gradient, `#a8edea`, `#3498db`) are no
longer used.

The numbers come from the script at the end of this page (WCAG 2.x relative
luminance) and were last computed on 2026-12-08. Re-run the script whenever a token
or the header banner file changes.

## Requirements (WCAG 2.1 AA)

- Text: 4.5:1. Large text (≥24px, or ≥18.66px bold): 3:1. All pairs below are
  checked at 4.5:1 regardless of size.
- Non-text (control boundaries, focus ring, icons that carry meaning): 3:1.

## Backgrounds

| Background | Colour | Where |
|---|---|---|
| `--bg` | `#f4f5f7` | Page, header, breadcrumb, home intro, footer |
| `--surface` | `#ffffff` | Cards and home tiles (tables on desktop, facts, prose) |
| `--surface-raised` | `#eef0f3` | Table headers, ability tiles, mobile row cards |
| Row hover | `--row-hover` `rgba(17,20,24,.035)` on `--surface` | Desktop table rows |
| Header banner | `site_banner_characterload1200x250.png` at opacity 0.25 over `--bg`; darkest pixel `#b8babc` | Site title, subtitle, nav |

Trial and About artwork is not a text background. It is drawn in its own layer
(`.has-art::before`): a band above the text on home tiles and on screens under
1024px, and a panel to the right of the text column from 1024px. So text on those
cards is text on `--surface`. Controls stay off the art too: from 1024px every
child of the hero, including the Download CSV button, is held to the text
column, so its border and focus ring sit on `--surface`.

The header banner is measured at its darkest pixel, because the text is dark. Any
crop that `background-size: cover` shows is at least this light.

## Text

| Token | Used for | bg | surface | surface-raised | row hover | header banner |
|---|---|---|---|---|---|---|
| `--text-heading` `#111418` | h1, h2, site title, fact values, table build names | 16.93 | 18.47 | 16.18 | 17.20 | 9.49 |
| `--text` `#1f242c` | Body, cells, h3, nav, `.btn`, handles, ability names | 14.29 | 15.59 | 13.66 | 14.52 | 8.01 |
| `--text-muted` `#59616c` | Labels, `th`, meta, breadcrumb, footer, assumed lines, character names, piece counts, "worn by" and "K wear" notes, 2-piece tags (0.75rem), the Top Builds Build link's trial and boss lines | 5.74 | 6.27 | 5.49 | 5.84 | not used |
| `--text-on-art` `#3d444e` | Header subtitle | 9.02 | – | – | – | **5.06** |
| `--link` `#0d6f45` | Links, home tile names, encounter nav | 5.70 | 6.22 | **5.45** | 5.79 | not used |
| `--link-hover` `#0a5a37` | Hovered links; hovered nav (on a `--surface` face) | 7.61 | 8.30 | 7.27 | 7.73 | not used |
| `--mythic` `#a3480a` | Mythic set name and "Mythic" tag (0.75rem) | 5.52 | 6.02 | **5.27** | 5.61 | – |
| DEV badge: `--text-heading` on `#f39c12` | Develop builds only, in the header | 8.42 | | | | |
| Skip link `#fff` on `--accent` | Focused skip link | 6.22 | | | | |

The lowest text ratios in use are on `--surface-raised`: `--mythic` at 5.27:1 and
`--link` at 5.45:1. Every text pair passes AA.

"Not used" marks pairs that do not occur. Muted text, links and link hover would
fail on the banner's darkest pixel (3.20–4.27), so the header uses `--text-on-art`
for its subtitle, and hovered nav links get a `--surface` face.

Only AA is claimed, not AAA (7:1). `--text-muted`, `--link` and `--mythic` are below
7:1 on every background.

## Non-text

| Element | Colour | bg | surface | surface-raised | header banner |
|---|---|---|---|---|---|
| Control border (`.btn`, selects, mobile action links) | `--control-border` `#7b8390` | 3.51 | 3.82 | **3.35** | not used |
| Focus ring (3px) and control hover border | `--accent` `#0d6f45` | 5.70 | 6.22 | 5.45 | 3.20 |
| Role icons | `--text-muted` | 5.74 | 6.27 | 5.49 | – |

Some colours are decorative and carry no information, so no ratio is required:

- `--border` (1.29:1 on `--surface`) and `--border-strong` (1.58:1) only separate areas.
- The `--brand-bar` header rule is also decorative.
- The Mythic tag's border (`--mythic-border`, about 2:1) is extra emphasis. The
  "Mythic" text is the cue.
- The 2-piece tag's border (`--border-strong`, 1.58:1 on `--surface`) only frames
  the tag. Its muted text ("Monster", "Arena" or "2-piece", 6.27:1) is the cue.

## Colour is not the only cue

| Pair | Ratio | Non-colour cue |
|---|---|---|
| `--link` vs `--text` | 2.51 | Links in running text are always underlined. In table cells, set lists, fact values and build names, the item itself is the link; the underline appears on hover and focus. |
| `--mythic` vs `--text` | 2.59 | Visible "Mythic" tag |
| Assumed line (muted) vs other lines | – | Dotted underline, plus sr-only "(assumed)" and a legend or note |

## Known limits

- **No `mask-image` support**: the art shows with a hard edge instead of a fade.
  Text never overlaps it, so no ratio changes.
- **Replacement art** for a trial or the About page needs no contrast check, as
  long as text and controls stay off it. A new header banner does need one: re-run the script.
- **Standalone pages**: `router.html` and `updates_directory.html` copy the same
  tokens and use the same flat pairs: text, muted, heading and link on `--bg` and
  `--surface`, and the control border on `--bg`. The tables above cover them.
- **Print** uses black on white, and hides the banner and the artwork.
- **Ability icons** are game images; they carry alt text and have no contrast
  requirement.
- **Archived updates** (`output/u48` to `u50`) were last rendered in December
  2026 with the current templates, and each carries its own copy of the artwork,
  so the values here apply to them. A later template change reaches them only
  when they are re-rendered.

## Script

<details>
<summary>contrast.py: run from the repo root with Pillow installed (<code>python3 contrast.py</code>)</summary>

```python
# WCAG 2.x contrast for the tokens in templates/base.html (light theme). Run from the repo root.
# Blending is in gamma-encoded sRGB, as browsers do it.
from pathlib import Path
from PIL import Image

def rgb(h): return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))
def lum(c):
    lin = [(v / 255) / 12.92 if v / 255 <= 0.04045 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
def ratio(a, b): hi, lo = sorted((lum(a), lum(b)), reverse=True); return (hi + 0.05) / (lo + 0.05)
def over(top, alpha, under): return tuple(alpha * t + (1 - alpha) * u for t, u in zip(top, under))

T = {k: rgb(v) for k, v in dict(
    bg='#f4f5f7', surface='#ffffff', raised='#eef0f3', control='#7b8390', heading='#111418',
    text='#1f242c', muted='#59616c', on_art='#3d444e', accent='#0d6f45', link='#0d6f45',
    link_hover='#0a5a37', mythic='#a3480a', dev='#f39c12', row='#111418', white='#ffffff').items()}

def darkest(path, alpha, under):
    """Darkest pixel of an opaque image drawn at `alpha` over `under` (worst case for dark text)."""
    im = Image.open(path).convert('RGB')
    data = im.get_flattened_data() if hasattr(im, 'get_flattened_data') else im.getdata()
    return min((over(p, alpha, under) for p in data), key=lum)

BG = {
    'bg': T['bg'], 'surface': T['surface'], 'surface-raised': T['raised'],
    'row hover': over(T['row'], 0.035, T['surface']),             # --row-hover on a card
    'header banner': darkest(Path('static/trial-backgrounds/site_banner_characterload1200x250.png'),
                             0.25, T['bg']),                      # .site-header::after, opacity .25
}
for fg in ['heading', 'text', 'muted', 'on_art', 'link', 'link_hover', 'mythic', 'control', 'accent']:
    print(f'{fg:11}', ' '.join(f'{k}={ratio(T[fg], v):.2f}' for k, v in BG.items()))
print('header banner darkest pixel', '#%02x%02x%02x' % tuple(round(v) for v in BG['header banner']))
print('skip link #fff on accent', f"{ratio(T['white'], T['accent']):.2f}")
print('DEV badge: heading on #f39c12', f"{ratio(T['heading'], T['dev']):.2f}")
print('mythic tag border on surface / raised', f"{ratio(over(T['mythic'], .45, T['surface']), T['surface']):.2f}",
      f"{ratio(over(T['mythic'], .45, T['raised']), T['raised']):.2f}")
print('link vs text', f"{ratio(T['link'], T['text']):.2f}", 'mythic vs text', f"{ratio(T['mythic'], T['text']):.2f}")
print('border / border-strong on surface', f"{ratio(rgb('#dfe3e8'), T['surface']):.2f}", f"{ratio(rgb('#c8ced6'), T['surface']):.2f}")
```

</details>
