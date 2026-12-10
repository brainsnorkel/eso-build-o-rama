# Visual design

This describes the design in `templates/` after the 2026 UI refresh. It replaces the
earlier "MMORPG" design (gradient page background, glass cards with `backdrop-filter`,
header shimmer, hover lift, pulsing DPS, emoji role markers). All of that was removed
on purpose; do not bring it back.

Where the styles live:

- `templates/base.html`: one inline `<style>` with the tokens and every shared
  component.
- `{% block page_styles %}` in each page template: rules for that page only.
- `templates/_macros.html`: shared markup (role icon, breadcrumb, build name, set
  list, mythic, 2-piece set, player cell, external link). Its styles are in
  `base.html`.
- `templates/router.html` and `templates/updates_directory.html` are standalone
  pages that do not extend `base.html`. Each has its own copy of the tokens, so a
  change to `:root` in `base.html` has to be made there too.

## Principles

- Light, flat and calm: a pale grey page, white cards with a hairline border. No
  decorative gradients, shadows, blur, glow or keyframe animation. (Gradients
  appear only as masks that fade artwork into a card.)
- The green brand stays, darkened for a light background: `--accent`/`--link`
  `#0d6f45`, plus a 3px teal `--brand-bar` rule at the top of the header.
- Colour is never the only cue. The mythic has a "Mythic" text tag, assumed skill
  lines are dotted and carry screen-reader text, and role icons carry
  screen-reader text.
- Game art is shown clearly, but text never sits on it. The art is its own layer
  that fades into the card: a band across the top of a home tile, or a panel on the
  right of a hero. The one exception is the header banner, kept faint at 25%.

## Tokens (`:root` in base.html)

| Token | Value | Use |
|---|---|---|
| `--bg` | `#f4f5f7` | Page and header background |
| `--surface` | `#ffffff` | Cards, tiles; the face of hovered header nav links |
| `--surface-raised` | `#eef0f3` | Table headers, ability tiles, mobile row cards |
| `--border` | `#dfe3e8` | Hairlines (cards, rows, sections) |
| `--border-strong` | `#c8ced6` | Table header rule, tile divider, 2-piece tag border |
| `--control-border` | `#7b8390` | Buttons, selects, mobile action links |
| `--row-hover` | `rgba(17,20,24,.035)` | Hovered table rows |
| `--text-heading` | `#111418` | h1, h2, fact values, build names in tables |
| `--text` | `#1f242c` | Body text, table cells, h3, nav links |
| `--text-muted` | `#59616c` | Labels, table headers, meta lines, role icons, assumed lines, 2-piece tags, "worn by" shares |
| `--text-on-art` | `#3d444e` | The header subtitle, which sits on the banner art |
| `--accent` | `#0d6f45` | Focus ring, skip link (white text), control hover border |
| `--brand-bar` | `#11998e` (develop: `#f39c12`) | Header top rule; DEV badge on develop |
| `--link` / `--link-hover` | `#0d6f45` / `#0a5a37` | Links |
| `--link-underline` | `rgba(13,111,69,.35)` | Resting link underline |
| `--mythic` / `--mythic-border` | `#a3480a` / `rgba(163,72,10,.45)` | Mythic set name and tag |
| `--art-band` | 6rem | Height of an artwork band (`.art-top`) |
| `--radius` / `--radius-sm` | 8px / 4px | Cards / tags and icons |
| `--sp-1` … `--sp-7` | 4, 8, 12, 16, 24, 32, 48px | Spacing |

The develop build overrides only `--brand-bar` and shows a DEV badge after the site
title. Contrast ratios for every pair are in `color_contrast_verification.md`.

## Type scale

| Element | Size / weight | Notes |
|---|---|---|
| Site title (`p.site-title`) | 1.25rem / 700 | A paragraph, not a heading |
| h1 | 1.75rem / 700 | 1.5rem at ≤768px. Build page: 1.5rem, and 1.375rem on mobile |
| h2 | 1.25rem / 600 | |
| h3 | 1rem / 600, `--text` | Build page bar headings: 0.875rem, muted |
| Body | 1rem, line-height 1.5 | |
| Tables | 0.9375rem | `.num`: tabular figures, no wrap |
| Labels, `th`, meta lines | 0.8125rem / 600, muted | Sentence case, no letter-spacing |
| Mythic and 2-piece tags | 0.75rem / 600 | |
| "worn by" shares (build page Sets fact) | 0.8125rem / 400, muted | |

## Components

- **Header**: `--bg` with a 3px `--brand-bar` top border and a hairline bottom
  border. The banner (`static/trial-backgrounds/site_banner_characterload1200x250.png`)
  is a `::after` layer at opacity 0.25, at most 1200px wide, masked so it fades out
  at both ends. Hovered and focused nav links get a `--surface` face. Below the site title, `p.subtitle` reads e.g.
  "Top ESO trial builds from ESO Logs · Update 51 · updated daily". Navigation is
  `.site-nav`: Other updates, Build Finder, About.
- **Breadcrumb** (`m.breadcrumb`): muted, with `/` separators. The current page is
  in `--text`.
- **Card** (`.card`): `--surface`, 1px `--border`, 8px radius and 24px padding
  (16px on mobile). `.card-head` puts the title on the left and actions on the
  right, and wraps on narrow screens.
- **Artwork** (`.has-art`): the element sets `--art: url(...)` and the art is drawn
  in a `::before` layer behind the content. Text is kept off it.
  - `.art-top`: a `--art-band` band across the top, faded out downwards by a mask;
    the content starts below it. Used for the home tiles.
  - `.art-right`: from 1024px, a panel on the right (`min(55%, 40rem)`) faded in
    from the left, with the text column held to the remaining width. Below 1024px
    it falls back to the `.art-top` band. Used for the trial and About heroes.
  - Every child of an `.art-right` card is held to the text column, including the
    trial hero's `.card-head` and its Download CSV button, so no text or control
    sits on art. The rule is `.has-art.art-right > *` (two classes), so a page's own
    `max-width` on a child, such as `.about-hero p`, cannot widen it over the art.
  - Print hides the art and drops the space and column limit kept for it.
  - The art files are opaque PNGs (`static/trial-backgrounds/`, 600×375, and
    `static/banners/about_banner.png`, 1280×720). Most carry a faint shield
    watermark from the source art.
- **Buttons** (`.btn`): transparent, 1px `--control-border`, 6px radius, padding
  6px 12px, 0.875rem/600; the border turns `--accent` on hover. Used for Download
  CSV, "View on ESO Logs", and the finder selects (weight 400) and Reset.
- **Links**: `--link` with an always-on 1px `--link-underline` underline, offset
  2px; `--link-hover` on hover. Inside table cells, set lists, fact values and
  build names the underline shows only on hover or focus.
- **External links** open in a new tab. Action links (`m.ext_link`) show a visible
  `↗`; content links (sets, mythic, mundus) do not. All of them carry the
  screen-reader note (see `accessibility.md`).
- **Tables**: wrapped in `.table-wrap` (`overflow-x: auto`). On phones it gets 5px
  of inline padding, cancelled by a matching negative margin, so the focus ring of
  a link on the edge of a row card is not clipped by the overflow.
  - `th`: `--surface-raised`, muted, 0.8125rem/600, padding 10px 12px, with an
    `--border-strong` rule below.
  - `td`: padding 10px 12px, a `--border` rule below, `vertical-align: top`.
  - Hovered rows get `--row-hover`.
- **Role icons** (`m.role_icon`): a monochrome SVG sprite at the top of `<body>`.
  - The symbols are `#ri-dps` (blade), `#ri-healer` (cross) and `#ri-tank`
    (shield), drawn in `currentColor` (`--text-muted`).
  - Each icon is followed by sr-only text: "DPS", "Healer" or "Tank".
  - An unknown role shows "–" with sr-only "Unknown".
- **Build name** (`m.build_name`): skill lines joined by " / ".
  - Base-class lines are bold.
  - An assumed line (padded from the player's class because no slotted ability
    proved it) is bold, muted and dotted-underlined, with a `title` and sr-only
    "(assumed)".
  - Pages with assumed lines show a one-line muted legend under the intro.
- **Set list** (`m.set_list`): `ul.set-list` with one set per line, then the
  mythic, then (build page Sets fact only) the model player's complete 2-piece
  sets. It shows "Various" when it has none of these.
- **Mythic** (`m.mythic`): the set name in `--mythic`, then a non-breaking space and
  a visible `.tag-mythic` reading "Mythic" (1px `--mythic-border`, padding 0 5px,
  4px radius).
  - The share is "worn by N of M players". In tables it is a `title` plus sr-only
    text; in the build page Sets fact it is the same `title` plus visible muted
    text ("worn by N of M"), which may wrap after "worn by" ("N of M" is joined
    by no-break spaces).
  - M is the row's and the page's player count (each player once). Aggregated
    (Top Builds) entries show no count, nor does a build whose stored player
    list is shorter than its count (it cannot be counted), nor a build with
    one player: "worn by 1 of 1" would only say that the model wears it, so
    M is always 2 or more.
  - The mythic is found from the gear `set_id` (sets.json type "Mythic", falling
    back to a name match). Without game data, no mythic is shown.
- **2-piece set** (`m.two_piece_set`, filter `two_piece_share`): per-boss build
  pages list, in the Sets fact after the signature sets and the mythic, each
  complete 2-piece set the model player wears (a monster set's head and
  shoulders, an arena weapon pair, a two-hander counting as both), Monster first,
  then Arena, then 2-piece, then by name. A set already listed as a signature set
  is not repeated. Trial tables, Top Builds pages, the Build Finder, home tiles and
  cards show none.
  - The set name is an ordinary set link, then a non-breaking space and a
    `.tag-2pc` reading "Monster", "Arena" or "2-piece". It is the Mythic tag's
    size and shape in `--text-muted`, with a 1px `--border-strong` border: the
    text is the cue, the border is decorative, and orange stays the mythic's. No
    piece count.
  - The share is visible muted text in `.set-share` (the `.mythic-share` style):
    "worn by N of M", counted as the mythic's (each player once, a player counting
    if any of their entries wears the set complete; M is 2 or more). One-player
    builds and lists that cannot be counted show the line without a share.
  - Leader note: a rival is a set the model's own entry does not wear. When more
    of the build's other players in the model's role wear a rival complete in the
    same slots (monster; weapons on the same bars) than N, the number of players
    who wear the model's set (the model included, any role), the share goes on
    "· K wear <set>". It names the rival most of those players wear (ties go to
    the alphabetically first name), and K counts every other player of the build
    who wears it, in any entry or role: "Crushing Wall Arena worn by 8 of 22 · 13
    wear Merciless Charge". The rival is plain text, so a line has one link. A
    player who wore both sets counts for each, so N + K can exceed M.
  - No-break spaces join "worn by" and "N of M ·", so no line starts with the
    "·". The note "K wear <set>" is an inline-block (`.set-share-note`) that
    keeps its own no-break space in "K wear": it moves to the next line whole,
    since a rival's name (or half of it) at the start of a line reads as one more
    set, and wraps inside itself only when wider than the line, never between K
    and "wear". The line wraps at its other spaces.
- **Player** (`m.player_cell`): `.player-handle` (600, `--text`) above
  `.player-char` (0.8125rem, muted). An anonymous player ('nil' or empty handle)
  shows only the character name, in the handle style.
- **Home tiles** (`.tile.has-art`): the whole tile is one link. The trial name
  (h3) is in `--link`. On hover the border turns `--accent` and the name is
  underlined. Tiles list only the two build-defining sets, never the mythic: a
  tile is a short teaser, and the trial page, finder and build page show the
  mythic.
- **Footer**: a hairline top border, muted 0.8125rem text.

## Page layouts

- **Trial and Top Builds** (`trial.html`):
  - The page opens with a breadcrumb and a hero card. The hero holds the h1, a
    muted subtitle, the assumed-line legend, Download CSV at the right of the text
    column, and an "Encounters" nav. The nav has two lists: bosses, then trash
    links on their own line.
  - Next comes one card per boss (h2), then the trash sections.
  - All sections use one table: Role | Build | Signature sets | Frequency | Top
    player | Links. Links holds "Build" (the local page) and "ESO Logs ↗" (the top
    player's fight).
  - Top Builds rows count a build over every trial and boss, but "Build" opens
    the build's page for one trial and boss, where its top player was found. So
    the link names them under "Build" on two muted lines (`.cell-sub`):
    "Rockgrove ›" (a no-break space keeps "›" with the trial, unless "Trial ›"
    alone is wider than the line, as with 200% text on the narrowest phones) and
    "Basks-In-Snakes". A line wraps only when a name is wider than the column.
    The build name is plain text in the heading colour, not a second link to
    that page.
  - Frequency (`m.frequency`) reads "P players" over "R reports", each counted
    once. Tables sort on entries (one per ranked appearance), so when a player
    has several the cell leads with them, one count per line: "48 entries",
    "32 players", "12 reports" (each line `nowrap`; the column is 6.5rem).
    Top Builds follows the same rule; the Build Finder puts "48 entries" over
    "32 players / 12 reports" (each count `nowrap`, so lines break at the slash).
- **Build page** (`build_page.html`):
  - **Header card**: the h1 build name with the "View on ESO Logs ↗" button at the
    right. Below it, a meta line (role · trial › boss · N players in M reports), a
    note naming any assumed lines, and a flat facts grid. When a player has more
    than one entry, the meta line reads "N entries from P players in M reports",
    as the trial table's Frequency cell leads with entries, so it always agrees
    with Other players.
  - **Facts grid**: Model player, Class, Mundus and Sets. It keeps the
    `.info-box`/`.label`/`.value` classes. Two equal columns from 769px (four would
    squeeze handles until they break mid-word); four from 1024px, at 1 : 1 : 1 : 1.6.
    On per-boss build pages at 768px and below, Sets (the longest fact) takes a
    row of its own (`grid-column: 1 / -1`) under the other three. The cell beside
    Mundus (2 columns, phones) or after it (4 columns, about 690-768px) stays
    empty; facts have no border or background, so it reads as space. Top Builds
    build pages list no 2-piece sets and keep the grid.
  - **Class fact**: the base class as the value, then detail lines:
    - The first is "+Line" for each borrowed line, "Pure class", "One line not
      detected" / "Two lines not detected" / "No class lines detected" (muted), or
      "No class skills slotted" (muted). An unrecognised class lists its lines.
    - "Assumed: <Line>, <Line>" (muted) follows "Pure class" or the borrowed lines
      when lines were filled in from the class. A subclassed build missing a line
      also gets the "not detected" line.
    - "Masteries: …" comes last when the model player has class masteries.
    - The assumed line is label first, like the masteries line, with each comma
      right after its name, so it wraps between words like ordinary text. Only
      when a name's last word and its comma are wider than the whole column (large
      text in a narrow column) can the browser's emergency break put the comma at
      the start of a line.
  - **Cards that follow**:
    - Abilities: h3 "Front bar" and "Back bar". Six tiles per row, up to 6rem
      wide, with 44px icons.
    - Gear: readable slot names; "—" for empty values; the mythic is tagged.
    - Champion points.
    - Other players (N): each player's best entry, limited to 45rem wide on
      desktop. On phones each player is one line (name left; metric with its unit
      and the 44px View link right) instead of a labelled card. The View link is
      a fixed column at the right of every row. When a handle cannot fit whole
      beside the metric, the metric moves to a second line next to View; a handle
      breaks only if it is wider than the whole name column.

## Responsive breakpoints

Desktop is the default. The `min-width: 1024px` queries are for the artwork panel, the four-column build facts and the Top Builds Links column.

| Query | What changes |
|---|---|
| `min-width: 1024px` | `.art-right` heroes: the art becomes a right-hand panel `min(55%, 40rem)` faded in from the left; the card's children are capped at `calc(100% - var(--art-width))`; padding-top returns to `--sp-5`. Narrower screens show the art as a `--art-band` band above the content. Build facts in 4 columns. Top Builds: Links `max(7rem, 144px)`, 9rem at the default text size, room for "Trial ›" and most boss names on a line each; with larger text it grows only once 7rem is wider, so the other columns keep their room |
| `min-width: 769px` and `max-width: 1023px` | `th`/`td` padding 8px 10px |
| `min-width: 769px` | Trial tables use `table-layout: fixed` with column widths: Role 3rem, Frequency 6.5rem, Links 7rem (Top Builds: `max(7rem, 144px)` from 1024px). Build facts in 2 columns (4 from 1024px). Other players limited to 45rem |
| `max-width: 768px` | See the mobile layout below |
| `max-width: 360px` | Ability tiles drop to 2 columns, so long names do not split mid-word |

### Mobile layout (≤768px)

- **Page**: container padding 12px, h1 1.5rem, card padding 16px.
- **Tables become one card per row**:
  - `thead` is visually hidden and `colgroup` is hidden.
  - Each `tr` is a `--surface-raised` card with a border and radius.
  - Each `td` is a two-column row. The label comes from `data-label` through
    `td::before`: 38% wide, left-aligned, muted 0.8125rem/600. The content is
    right-aligned and wraps.
  - The Role cell is 1.25rem.
  - In the gear table, the Slot cell becomes the card title, with no label.
- **Touch targets**:
  - Header nav links, breadcrumb links, encounter links and `.btn` are at least
    44px tall.
  - Links in the "Links" and "ESO Logs" cells are at least 44px tall, with a
    1px `--control-border` outline. On Top Builds the box around "Build" also
    holds its trial and boss lines.
  - Other content links in cells and facts get 4px vertical padding, which gives
    targets of 24px or more.
- **Grids**: ability tiles use 3 columns; facts use `minmax(140px, 1fr)`, with a
  per-boss build page's Sets fact across the whole row.

## Social cards

Every page has its own Open Graph / Twitter card, a 1200x630 PNG drawn by
`src/eso_build_o_rama/social_cards.py` when the pages are generated. The card
follows the site's rules:

- White surface, the 6px `--brand-bar` rule across the top, and text in the
  `:root` colours (heading, text, muted, link green for sets, `--mythic` for the
  mythic with its "Mythic" tag). Every text colour passes AA on white.
- The page's art is a band across the top that fades into the surface, as on
  the home tiles. Text never sits on it. The band takes whatever height the text
  leaves, in 8px steps from 128px (capped at 400px, more than any card leaves),
  so every card's text ends about the same distance above the footer. The site
  card has no footer line, so its text runs down to the safe margin instead.
  Without art it is a plain 112px strip with "ESOBuild.com" (left out when the
  title names the site).
- Most trial pictures carry a translucent crest watermark on their left side
  (x < 570 of 1200); their band is cut from the clear part to its right.
- Text is Inter (bundled, SIL OFL), left-aligned, inside a 56px safe margin
  (X crops cards to about 2:1). The footer is "esobuild.com" and the update
  (a card whose title names the site, the site card and About, leaves the
  domain out; the site card serves whichever update is active, so it has no
  footer line at all).
- Content per page:
  - **Build**: the skill lines as the title (assumed lines dotted and muted, as
    on the page), role and class ("Tank · Arcanist, subclassed with
    Assassination and Dawn's Wrath"), the model player's class masteries when
    any were seen ("Masteries: Above and Beyond · An Eye for Exploitation",
    muted, under the class line), trial › boss, the two sets and the mythic
    with "worn by N of M" (players, as the page counts them; left out where
    the page shows none, as for a build with one player), and in a reserved
    right column the model player's metric with its own unit (DPS, HPS or CPM),
    handle and popularity; the column's last line sits level with the last set
    row. With masteries and a two-line title the divider rule gives way to a
    plain gap, and if that is still not enough the title steps down a size:
    the masteries line is never dropped, since the alt text names them.
    Assumed lines keep the site's dotted underline, which skips
    descenders.
  - **Top Builds build**: the same, with "Top Builds · Ossein Cage, Lucent
    Citadel, Sanity's Edge and 4 more trials" (newest first) in place of the
    boss. Its players and reports count each player and report once, though
    the build is ranked by its entries summed over every boss.
  - **Trial**: name, build and boss counts as numerals, the encounters in page
    order, and the most common DPS build with the bosses it is most common on.
  - **Home, Top Builds, Build Finder, About and Updates**: title, counts as
    numerals ("1 trial", "14 trials"), and one line about the page. Top Builds
    names the trials its ranking draws on ("from Sunspire to Ossein Cage", as
    its page does); Updates names its range ("from Update 48 to Update 51").
    Build Finder shows a strip of six trials' art, edge to edge, so it does not
    look like Top Builds.
  - **Root router**: the site card ("ESOBuild.com" and one line), which is
    also the fallback for any card that cannot be drawn.
- Nothing is clipped: text that does not fit is set smaller, then ellipsized.
  A trial's boss list takes one line instead of two when room is short. Then
  optional groups (the sets of a trial's top build, the boss list, the rule)
  are dropped whole before anything reaches the footer. A list whose shown
  names contain "and" ("Jynorah and Skorkhif") is joined with " · ". A wrapped
  list never ends a line on its separator, and shortened text never ends on a
  joining word ("subclassed with…", "and…").
- A card that cannot be drawn is replaced by the site card, with the site
  card's alt text, so a card problem never stops a page from being written.

`og:image:alt` describes the card in words, and the build pages' descriptions use
the same facts.

## Motion and print

- The only motion is a 0.12s colour and border transition on links and `.btn`.
  There are no keyframes.
- `@media (prefers-reduced-motion: reduce)` turns off every animation and
  transition.
- Print: white background and black text. The banner, artwork, nav and skip link
  are hidden.

## Browser support

The artwork fades use `mask-image` (with the `-webkit-` prefix for Safari and older
Chrome). A browser without mask support shows the art with a hard edge instead of
a fade. Text never overlaps the art, so contrast is unaffected.
