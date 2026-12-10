# Accessibility

ESO Build-O-Rama aims for **WCAG 2.1 Level AA**. This page describes what the
current templates (after the 2026 UI refresh) do. Shared markup lives in
`templates/_macros.html`, and its styles are in `templates/base.html`.

## Keyboard and focus

- **Skip link**: "Skip to main content" is the first focusable element.
  - It sits above the page (`transform: translateY(-100%)`) and moves into view on
    focus, so no text size leaves part of it showing.
  - It is white text on `--accent` (6.22:1).
- **Focus ring**: `:focus-visible` draws a 3px solid `--accent` (`#0d6f45`) outline
  with a 2px offset. Mouse focus draws no ring. On phones `.table-wrap` keeps 5px
  of room inside its overflow clip, so rings on links at a row's edge stay whole.
- **Tab order**: follows the visual order.
- **Duplicate links**: on trial tables, the build name repeats the row's "Build"
  link. It is taken out of the tab order and hidden from assistive technology
  (`tabindex="-1" aria-hidden="true"`), and an sr-only copy keeps the name
  readable in the cell. On Top Builds the name is plain text: as a link it would
  open the build's page for one trial and boss without saying so (see Tables).

## Landmarks and headings

- **Landmarks**:
  - `header role="banner"`, `main role="main" id="main-content"` and
    `footer role="contentinfo"`.
  - Navigation regions are labelled "Site", "Breadcrumb", and "Encounters" (trial
    pages).
- **Site name**: `p.site-title`, not a heading, so each page has exactly one h1
  (checked by `tests/test_page_render.py`).

| Page | Heading structure |
|---|---|
| Home | h1 title, sr-only h2 "Trials", one h3 per tile |
| Trial / Top Builds | h1 trial name, h2 per boss and per trash section |
| Build page | h1 build name; h2 Abilities, Gear, Champion points, Other players (N); h3 Front bar and Back bar |
| Build Finder | h1 only |
| About | h1, h2 per section |

## Screen reader text

- **Role icons**: monochrome inline SVGs from the sprite in `base.html`.
  - Each `<svg>` has `aria-hidden="true" focusable="false"` and is followed by
    sr-only "DPS", "Healer" or "Tank".
  - An unknown role shows "–" (hidden) with sr-only "Unknown".
  - Emoji are no longer used.
- **External links** all open in a new tab with `rel="noopener noreferrer"` and say
  so.
  - Links without an `aria-label` contain sr-only " (opens in new tab)".
  - Links with an `aria-label` end it with "(opens in new tab)".
  - Action links also show a visible `↗`, which is `aria-hidden`.
  - `test_text_guards_on_every_page` fails if any new-tab link lacks the note.
- **Assumed skill lines**: a line filled in from the player's class (not proved by
  a slotted ability) is dotted and muted.
  - It carries a `title` and sr-only "(assumed)".
  - Pages that show such lines add a one-line legend.
  - The build page names the lines in a note, e.g. "Living Death was not slotted on
    the bars; it is assumed from the player's class and shown dotted."
- **Mythic and 2-piece shares**: in tables, the mythic's "worn by N of M players"
  is sr-only text plus a `title`. On the build page it is the same `title` plus
  visible text. The mythic itself has a visible "Mythic" tag, so colour is not the
  only cue.
  - The build page Sets fact also lists the model player's complete 2-piece sets,
    each with a visible "Monster", "Arena" or "2-piece" tag and visible "worn by N
    of M" (no `title`). When a line names a rival set ("· 13 wear Merciless
    Charge"), the "·" is `aria-hidden` and sr-only text puts a ";" and a no-break
    space in its place (Chromium's text runs drop the ordinary space after it),
    so a screen reader reads "worn by 8 of 22; 13 wear Merciless Charge". The
    rival is plain text, so each line has one link and one tab stop.
  - A player counts for each set they wore: one who wore both the model's set and
    the rival is in both N and K, so N + K can exceed M.
  - A build with one player has no share in any form, since "worn by 1 of 1"
    tells a reader nothing. `test_text_guards_on_every_page` fails if "worn by
    1 of 1" reaches visible, `title` or sr-only text, 2-piece lines included.
- **Home tiles**: each tile is one link, named by its h3 (`aria-labelledby`) and
  described by its timestamp and body (`aria-describedby`).
- **Build Finder**: the selects have `<label>`s, and the result count is
  `aria-live="polite"`. Without JavaScript the filters stay hidden and a
  `<noscript>` note says the full list is shown.

## Tables

- Every table has an sr-only `<caption>` and `th scope="col"`.
- Every `td` has a `data-label`, which `td::before` shows as the cell label on
  mobile. This is CSS generated content, and screen readers generally announce it
  with the value.
- Row "Build" links have an `aria-label` such as "View build page: <name>, <set> +
  <set>", so within a section one link name never leads to two different build
  pages. Build Finder links keep their "View Build: …" labels.
- A Top Builds row counts its build over every trial and boss, but its links open
  the build's page for one trial and boss, where its top player was found. The
  Build link names them inside the link, on two muted lines under "Build"
  ("Rockgrove ›", "Basks-In-Snakes"), so hover, the focus ring and the phone's
  bordered box cover them, and in its label: "Build, Rockgrove, Basks-In-Snakes:
  <name>, <set> + <set>". The label starts with the visible words, in the same
  order, so it contains the link's visible text (WCAG 2.5.3, label in name). It
  uses commas for "›", which screen readers read in different ways or skip.

## Visual

- **Contrast**: every text pair is at least 4.5:1, and every control boundary and
  focus ring is at least 3:1. The full table is in `color_contrast_verification.md`.
- **Colour is never the only cue**: links in running text are underlined, the
  mythic has a text tag, assumed lines have a dotted underline and sr-only text,
  and roles have sr-only text.
- **Touch targets** (≤768px):
  - **Action controls**: at least 44px tall. This covers `.btn` (CSV, View on ESO
    Logs, finder controls), header nav, breadcrumb and encounter links, and the
    links in the "Links" and "ESO Logs" cells, which also get a visible
    `--control-border` outline.
  - **Content links** (set, mythic, mundus, build and trial names in cells and
    facts): 4px vertical padding, for targets of 24px or more (WCAG 2.5.8).
- **Text resize**: layouts were checked at 200% text. Ability names wrap between
  words, and the skip link stays hidden until focused.
- **Reduced motion**: the only motion is a 0.12s colour and border transition.
  `prefers-reduced-motion: reduce` turns off all transitions and animations, and
  there are no keyframe animations.

## How it is checked

- `tests/test_page_render.py` renders the real templates over fixture data. It
  checks:
  - one h1 per page;
  - `data-label` on every `td`;
  - the new-tab note on every new-tab link;
  - that no "Build" link label leads to two different pages within a section;
  - that every row's "Build" link label contains the link's visible words, in
    order (WCAG 2.5.3);
  - that each Top Builds "Build" link names, visibly and in its label, the trial
    and boss of the page it opens, and that this page's model player is the
    row's top player;
  - that no CSS rule on the Top Builds page hides those trial and boss lines
    (`display: none`, `visibility: hidden`, `clip`, a zero font size or
    opacity), on any screen;
  - that trial and boss names with `"`, `<`, `&` or `'` are escaped once in the
    Top Builds "Build" link;
  - visible text with sr-only content excluded;
  - each 2-piece line as a screen reader gets it (`aria-hidden` parts left out,
    sr-only text kept).
- During the refresh, offline renders of u48 to u51 were spot-checked in
  screenshots at 390, 900 and 1280px wide and at 200% text. Touch targets were
  measured at 500px: 26px for content links and 44px for action links.
- A manual screen reader pass (NVDA, VoiceOver) has not been repeated since the
  refresh.

## Known limitations

- **ESO-Hub tooltips** come from a third-party script (`eso-hub.com/js/external/tooltips.js`).
  - It adds a tooltip on mouse hover to links whose URL matches an ESO-Hub set
    page. It has no keyboard trigger. Everything in the tooltip is also on the
    linked page.
  - On mobile user agents its first tap shows the tooltip and the second tap
    opens the page in the same tab, despite `target="_blank"`.
  - Mundus links (`/en/mundus-stones/…`) match none of its patterns and get no
    tooltip.
- **Artwork** is decorative (a CSS background layer, no alt text needed). Text is
  kept off it, so it never lowers text contrast. The header banner is the
  exception, and its subtitle colour is chosen for the banner's darkest pixel. See
  `color_contrast_verification.md`.
- **Ability icons** are game images. Their alt text is "<ability> from <skill line>".
- **External sites** (ESO Logs, ESO-Hub) are outside our control.
- **Archived updates** (`output/u48` to `u50`) are committed HTML from their
  last render (December 2026, with the current templates), so this page covers
  them too. A later template change reaches them only when they are re-rendered.

## Reporting issues

Open an issue at [GitHub Issues](https://github.com/brainsnorkel/eso-build-o-rama/issues)
with the `accessibility` label.

## Standards

[WCAG 2.1](https://www.w3.org/WAI/WCAG21/quickref/) ·
[ARIA Authoring Practices](https://www.w3.org/WAI/ARIA/apg/) ·
[WebAIM](https://webaim.org/)

Last updated: 2026-12-08 (UI refresh).
