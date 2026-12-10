# Complete 2-piece sets: decision record and plan

A complete 2-piece set ("2pc" below) is a two-piece set worn complete on a live bar: a monster set's head and
shoulders, an arena or Asylum weapon pair, or one of a few jewellery sets. On 2026-12-09 the owner decided that
build pages list them and that they never change what makes a build. This document records that decision, the
evidence for it, the detection rule and the numbers the tests pin.

Work is tracked under epic `eso-build-o-rama-ka9`; short bead ids below (`yzl`, `c8e`) drop the
`eso-build-o-rama-` prefix. Beads are issues in the project's bd tracker (`bd show eso-build-o-rama-yzl`); a
clone's `.beads/issues.jsonl` may not have them, so the text says what each one is for. Tracked data means the
fixture (`tests/fixtures/u51_sample_builds.json`) and the archived `output/u48/builds.json`,
`output/u49/builds.json` and `output/u50/builds.json`. u51 figures come from the live `/u51/builds.json` as
downloaded during the research on 2026-12-09 (the u51 snapshot, kept with the research scripts; §6.8); it is
not tracked, so no test uses it. A
citation such as "(data-quant §4.1)" names a section of a research report, and a script name such as
`final_rule.py` names the analysis script that measured a figure; §6.1 says where both are kept.

## Delivery

| Step | Bead | What it adds | What readers see |
|---|---|---|---|
| PR 1 | `yzl` | `GameData.complete_two_piece_sets(gear)` (§4.1), its reference cases and reconciliation pins; four identity guards (§2); the CLAUDE.md identity bullet; a freeze-commit step in `docs/UPDATE_FLIP.md` §2 | No change |
| PR 1b | `ka9.2` | The one-player rule for the mythic share, and its guard (§4.4) | One-player builds lose "worn by 1 of 1" on build pages, trial tables, the Build Finder and social cards |
| PR 2 | `c8e` | The build-page lines and leader notes (§4.2, §4.3), the About sentence (§5), doc updates and render pins | Per-boss build pages on `/u51/` list the model player's complete 2pc sets |

PR 1b merges before PR 2. Until PR 2 merges, no page shows a 2pc line; §4.2, §4.3 and §4.5 describe what it
adds. The archives u48-u50 gain the lines when they are next regenerated: `o56` regenerates them after PR 2, and
after `3or.7` has repaired u49 (done 2026-12-10; see the note at the start of §6). After PR 2 the owner reviews the lines live and decides the next surface (D8,
`7ah`).

## 1. The owner's questions, answered

| Question | Answer |
|---|---|
| Should complete 2-piece sets be part of "the same build"? | No, for every role. They are displayed attributes of a build, like the mythic. |
| What would that do to slugs? Leave 2pc out of them for reverse compatibility? | Putting 2pc in slugs would keep only 47 of 614 u51 build URLs, and 236 pages would vanish (slug-urls §3). Making 2pc part of identity while leaving slugs alone is not viable: two builds would share one file 23 times in u51 (code-impact §5). So slugs never change because of 2pc: 2pc stays out of slugs, filenames, canonicals and tldr names permanently. The deciding reasons are forward ones (coverage and churn); backward compatibility is a smaller, secondary benefit, because 26% of u51 build URLs already die within 28 days and every update flip moves all URLs (slug-urls §2). |
| What would it do to the UX? | PR 2 makes the per-boss build page Sets fact list the model player's complete 2pc sets with a tag and "worn by N of M"; Top Builds (tldr-*) pages show none. A short note names a rival set when more of the build's other players in the model's role wear it than the N who wear the model's set (§4.3). Builds with one player show no share. For the owner's examples (u51 snapshot; §5, D4): Merciless Charge is named on 215 of the 255 DPS builds where it is worn complete; Symphony of Blades on 24 of the 47 healer builds where someone wears it complete, and Baron Zaudrus on 13 of 17 such tank builds, mostly as one player's pick; Nunatak is never worn complete, so it gets no line and shows only in the Gear table. Elsewhere on the site only the one-player rule shows (PR 1b): one-player builds lose "worn by 1 of 1" on trial tables, the Build Finder and cards. Nothing else changes until the owner has seen the lines live. |

## 2. Decision

### Context

- A complete 2-piece set is a catalogue set with `max_equip == 2` (134 sets in the u51 bundle) that reaches 2
  pieces on a live bar: monster head + shoulders (Symphony of Blades, Baron Zaudrus, Nunatak), arena and Asylum
  weapons (a two-hander counts 2), and a few jewellery sets (Broken Soul).
- Build identity: the slug is 3 sorted subclasses plus the top-2 `sets_equipped` entries with at least 4
  pieces (`PlayerBuild.get_build_slug`). Builds consolidate on (trial, boss, slug). Thresholds count entries:
  DPS at least 5, tank and healer at least 2. Top Builds groups on (role, slug). Pages are
  `{trial}-{boss}-{slug}.html` and `tldr-{slug}.html`.

### Decision

Complete 2pc sets are displayed attributes of a build. They are never part of the slug, page filenames,
canonicals, the (trial, boss, slug) consolidation key, the publication thresholds or the Top Builds key, for any
role. They are derived at render time from stored gear by set_id. There is no builds.json schema change, no scan
change and no change to the deploy workflow or the pre-deploy guard.

### Why (forward evidence first)

1. **Coverage.** With all complete 2pc sets in the key, u51 publishable builds fall from 178 to 78 (healer), 160
   to 96 (tank) and 260 to 210 (DPS). 25 trial/boss/role cells lose every build (16 healer, 7 tank, 2 DPS), and
   only 35.7% of healer entries stay in a published build (data-quant §4.1). Top Builds healer #1 would fall
   from 65 entries to 16 (data-quant §4.5). Support builds have a median of 2 entries against a threshold of 2:
   68.5% of healer and 73.8% of tank builds sit exactly on it, so no threshold unit rescues a split
   (advocate §2.5).
2. **Churn.** Healer builds keep their full 2pc signature across updates only about 32% of the time
   (data-quant §7.2). The DPS arena split follows the encounter, not the build: Crushing Wall is 53.2% of trash
   entries but 11.1% of boss entries (ux §2.5). The site already shows that divide (boss pages vs Trash Builds).
3. **URLs.** 2pc in the slug keeps only 47 of 614 u51 URLs, 236 pages vanish, and 28-day URL survival falls from
   74% to 65% (slug-urls §3). Identity without a slug change writes two variants to one file in 23 u51 cases
   (code-impact §5).
4. **Backward compatibility (secondary).** 26% of u51 build URLs already die within 28 days (2.4% a day; 877
   distinct URLs in 30 days for about 580 pages). Every update flip moves all URLs to a new `/uNN/`, and 5 of 5
   sampled indexed deep links already 404 (slug-urls §2). Stable slugs are a small bonus, not the reason.

### Consequences

- 0 URL, slug, threshold or coverage change. Four permanent tests, added in PR 1, enforce this:
  - a slug recompute from stored gear fails if a change to the scan-time set count or to
    `PlayerBuild.get_build_slug` moves any stored slug, 2pc included, or if a stored player's scan-time
    signature sets (`BuildAnalyzer.signature_sets`) name a set with `max_equip` 2;
  - no stored signature set (`CommonBuild.sets`), and no stored `sets_equipped` count of 4 or more (the only
    way into a slug), names a set with `max_equip` 2;
  - a scan of synthetic players who differ only in their complete 2pc sets publishes one build per role,
    counting all of them, with exactly its role's threshold of players: it runs the (trial, boss, slug)
    consolidation and the thresholds;
  - archive sitemaps and filenames are reproduced exactly (the URL contract); its renders also run the Top
    Builds (role, slug) key on the stored builds.

  The second and the last read stored values: they pin the stored data and the archive URLs. The first runs
  the scan-time steps that name every live `/u51/` URL, and the third the rest of the scan, on synthetic
  players.
- Once PR 2 ships, readers see each model player's 2pc choice and how common it is. For DPS the model's choice
  is usually the build's: 216 of 268 u51 DPS lines show a set most of the build's players wear, and 26 of the 43
  minority lines get a leader note. For supports the share is the signal, not the note: of the 344 healer and
  tank lines with a share, 149 read "worn by 1 of 2" and 55 are minorities, of which 11 get a leader note; 78
  one-player builds show no share (u51 snapshot, leader rule of §4.3). code-impact §8's "521 of 614
  representative" also counts 43 other builds with no line, 78 one-player builds and 142 builds whose lines
  include an exact half such as "worn by 1 of 2" and none below half. On 258 of the 493 builds that show a share,
  every line is a strict majority.
- Support pages show the choice of the build's top player in its role. Since PR #23 (`d93`),
  `models.select_best_player` picks healers by HPS and tanks by CPM at scan time, and PR 2 derives the lines
  from `best_player`. The tracked 2pc pins do not move, because build pages render the stored `best_player`
  (§5, D5).
- Per-build shares are thin for supports (median 2 players). The proposed next surface is a per-trial
  "2-piece picks" panel (D8).
- Single monster pieces are not shown in the first release. The owner's own example, Nunatak, is never worn
  complete in u51 (0 complete vs 23 single-piece tank heads). Under D4 (a) it gets no line and no panel entry;
  it shows only in the Gear table of the 6 u51 tank pages whose model wears a Nunatak head.
- The one-player rule ships first, in its own PR (PR 1b, `ka9.2`). It removes "worn by 1 of 1" from the mythic
  share on build pages, trial tables, the Build Finder and social cards: 59/73/73 builds in the u48/u49/u50
  renders and 30 live u51 pages. The card file names of those builds change. This is harmless because u51 cards
  are redrawn on every run, and archive cards only on regeneration. Top Builds rows and tldr pages never show a
  count, so they do not change.
- Tests pin numbers to tracked data. Any PR that rewrites those files must update the pins; `3or.7` (the u49
  repair) is the known case, and its u49 pins live in PR 1, PR 1b and PR 2 (§6.7).
- Rollback: revert PR 2. The next hourly run, or one dispatched right away, republishes `/u51/` without the
  lines. PR 1 changes no output, but every hourly run imports `game_data.py` (`main.py` imports
  `page_generator.py`, which imports it), so PR 1 needs the same Python 3.13 test check as PR 2
  (`.github/workflows/tests.yml`).

## 3. Alternatives considered

| Option | What it changes | Measured cost (u51 unless noted) | Verdict |
|---|---|---|---|
| A. Display only | Sets-fact lines; identity unchanged | +368 B raw median per build page (ux §8); 0 URL, slug, threshold or coverage change | **Chosen** |
| B1. All complete 2pc in identity | slug, key, thresholds, Top Builds key | healer 178 → 78, tank 160 → 96, DPS 260 → 210; 25 cells empty; Top Builds healer #1 65 → 16 entries (data-quant §4.1, §4.5) | Rejected |
| B1-V4. Tank and healer monster sets only | as B1, supports only | healer 178 → 120, tank 160 → 109; 15 cells lost | Rejected |
| B1-V6. DPS arena sets only | as B1, DPS only | DPS 260 → 215; about 77% of DPS URLs move | Rejected |
| B2. 2pc appended to slugs | new URLs for most builds | 47/614 URLs kept; 236 pages vanish; 28-day survival 74% → 65% (64% with a modal-label slug); even "modal variant keeps the old slug" loses 24/41/61% of DPS/tank/healer pages (slug-urls §3) | Rejected |
| C. Identity without a slug change | key changes, filenames do not | 23 two-variants-one-file cases; corrupts the `main.py` fresh/saved merge; duplicate sitemap and Finder URLs, the existing two-builds-one-page defect (`58f`) at 23 times the scale (code-impact §5) | Not viable |
| D. Variant blocks on the page (advocate report) | DPS sections with their own model player | 12 u51 families, 22 pages; a second model player with mundus gaps; blocks appear and vanish between hourly rescans | Deferred |
| E. Persisted variant key (advocate report) | new builds.json field | Not needed: 100% of set pieces in u48-u51 resolve by set_id at render time (code-impact §7) | Rejected |
| F. 2pc on every surface at once (ux A2) | trial tables, Finder, picks panel, breakdown | gzip +2.4% on build pages (with breakdown and Other players column), +7.7% on trial pages, +16.7% to +25.7% on the Finder (ux §8) | Staged: build page first |

## 4. The rule

### 4.1 Detection: `GameData.complete_two_piece_sets(gear)` (PR 1)

The helper ports `complete` from the oracle script `final_rule.py`. Its 30 reference cases come from
`dr_complete.py`, whose own rule treats a piece with an empty item_name and a known set_id as absent. All 30
cases give the same result under both rules, so one extra test case, in which such a piece counts as present,
tells them apart. PR 1 copies the 30 cases verbatim into `tests/test_game_data.py`.

- **Accessor.** One accessor reads each slot (`.get` for a dict or any other mapping, `getattr` otherwise), so
  the helper accepts `models.GearPiece` and the 30 dict cases. A None item_name or set_name reads as an empty
  string.
- **Scope.** Catalogue `max_equip == 2`.
- **Presence.** A piece is present when its `item_name` is non-empty or its set_id is known. Stored Huntsman's
  Warmask heads have an empty item_name: 201 in u48 and 71 in u49.
- **Canonical id.** Use the set_id when it is known. Otherwise try the exact name, then the name without a
  leading "Perfected ". Fold the result to `unperfected_id`. 73.4% of stored 2pc names are "Perfected ...".
- **Counting.** Body and jewellery pieces count on every live bar; weapons count only on their own bar.
- **Main hand.** It counts 2 when it is a two-hander (matched by whole-word, case-insensitive weapon nouns,
  trying "Battle Axe" before "Axe") and that bar's off hand is absent. A main hand that matches no noun and has
  no off hand also counts 2. Otherwise it counts 1. Nouns classify 31,298 of 31,298 stored weapons. The test is
  public (`is_two_handed`) so the two-hander keyword fix (`ynv`) can reuse it.
- **Ignored and locked.** slot_14 and slot_15 (poisons) are ignored. Oakensoul Ring (set 658 in the neck or a
  ring slot) leaves only bar 1 live.
- **Complete.** The count on some live bar is at least 2.
- **Family.** Set by worn slot, not by catalogue type: head/shoulders is monster, weapon slots are weapon, and
  jewellery or mixed covers the rest. Using slots catches Tarcyr and Mylenne Moon-Caller, which are typed None.
- **Kind tag.** Monster; Arena (a weapon set whose catalogue type is Arena or Trial: the owner counts the Asylum
  weapons, such as Timeless Blessing, as arena weapons); otherwise "2-piece" (jewellery and other 2-piece sets,
  such as Broken Soul).
- **Result.** One entry per complete set, with its canonical set_id, catalogue name, kind, family and the bars
  it is complete on, sorted Monster, Arena, 2-piece, then by name.
- **Stored set counts are not used.** The helper never reads `sets_equipped` or a piece's `bar`.
  `sets_equipped` counts a Maelstrom "Battle Axe" or "Maul" as one piece of Merciless Charge, not two:
  BuildAnalyzer spells these two-handers "battleaxe" and "warhammer", which match neither name. This affects
  7/21/10 main hands in u48/u49/u50 and 18 in the u51 snapshot (§6.2). Body pieces all carry bar 1, so `bar`
  cannot say which bars a set is complete on.

### 4.2 Display: the build page Sets fact (PR 2)

PR 2 (`c8e`) adds these lines. Until it merges, build pages show no 2pc line.

- **Which sets.** One line per complete 2pc set of the model player (`best_player`) on per-boss build pages,
  after the signature sets and the mythic. Sort order is Monster, Arena, 2-piece, then name. A set already
  listed as a signature set is skipped (0 cases in tracked data and the u51 snapshot).
- **Line content.** Each line has the ESO-Hub link, the tag and "worn by N of M". There are no piece counts. A
  leader name is plain text, so each line has one link and one tab stop; the "·" is aria-hidden.
- **How shares are counted.** The same way as `_mythic_share`: players once by `identity_key` over
  `countable_players`; a player counts if any of their entries wears the set complete. Aggregated builds get no
  lines: tldr pages show no 2pc lines (the model's pick is a minority of the aggregate's players on 8 of 23 u51
  lines). Counts are None for uncountable player lists and for builds with fewer than 2 distinct players
  (§4.4).
- **Failure.** `_two_piece_share` never raises. On an exception it logs one ERROR naming the page and returns
  no lines. A raise would drop the build page while the sitemap still lists it, so the pre-deploy guard would
  fail every hourly deploy until a fix merged.

### 4.3 Leader note ("· K wear X") (PR 2)

- A rival is a set the model's own entry does not wear. The line's group is: monster; weapon complete on the same
  bars; otherwise the family.
- **Gate.** A rival's gating count is the number of players other than the model who have an entry in the
  model's role that wears the rival complete in the line's group. Rivals are ranked by that count, and ties
  between rivals go to the alphabetically first name. The note appears only when the top rival's gating count
  is strictly greater than N; a tie with the model shows no note.
- **Shown count.** K is the number of the build's players other than the model who wear the rival complete in
  any entry, whatever the group or role. It is never below the gating count, so a shown note always has K > N,
  and the model is never counted on both sides.
- **No sum bound.** N + K can exceed M only when another player wore both sets (0 cases in tracked data and the
  u51 snapshot). A player counts for each set they wore; PR 2's About sentence and its `docs/accessibility.md`
  update say so.
- **Measured.** Notes: fixture 0, u48 39, u49 18, u50 22, u51 snapshot 37 (`leader_merge.py`).
- **Example** (u50 Ossein Cage › Jynorah and Skorkhif): "Crushing Wall Arena worn by 8 of 22 · 13 wear
  Merciless Charge".

### 4.4 One-player rule (PR 1b)

PR 1b (`ka9.2`) makes the mythic share None when a build has fewer than 2 distinct players, everywhere:
visible text, title, sr-only text and social cards; PR 2's 2pc shares follow the same rule. PR 1b also adds
this pattern to `FORBIDDEN_TEXT` in `tests/test_page_render.py`, which checks raw HTML:

`[Ww]orn(?:&nbsp;|\s|\xa0)+by(?:&nbsp;|\s|\xa0)+1(?:&nbsp;|\s|\xa0)+of(?:&nbsp;|\s|\xa0)+1(?!\d)`

PR 1b ships first. It applies the rule to the mythic share through a small shared counter, which must not
raise because trial pages render without a try. It does not depend on PR 1. PR 2 reuses the counter for the
2pc lines. Suppressed shares: mythic 59/73/73 in the u48/u49/u50 renders (30
live u51 pages); 2pc 99/143/175 (u51 snapshot 86).

### 4.5 Fixture lines (pinned in PR 2)

| Fixture build | Line(s) |
|---|---|
| AA Trash Builds; AA Varlariel | Merciless Charge, Arena, worn by 2 of 3 |
| SO The Serpent (tank) | Merciless Charge, Arena, worn by 2 of 2 |
| SO The Serpent (healer) | Ozezan the Inferno, Monster, 2 of 2; then Grand Rejuvenation, Arena, 2 of 2 |
| MoL Zhaj'hassa (tank) | Crushing Wall, Arena, worn by 1 of 2 |
| LC Zilyesset / Count Ryelaz | Merciless Charge, Arena, worn by 3 of 3 |
| MoL Trash Builds; KA Lord Falgravn | none |

## 5. Owner decisions

On 2026-12-09 the owner answered D1 to D4, D6, D3c, the tag wording (D3b) and the About sentence; D5 was
settled when PR #23 (`d93`) merged. D8 is decided at the live review after PR 2.

| Id | Question | Answer | Bead |
|---|---|---|---|
| D1 | Part of build identity for any role? | (a) No, for every role. | `w7d` |
| D2 | Leave 2pc out of slugs? | (a) Yes, permanently, for forward reasons. | `w7d` |
| D3 | Which surfaces first? | (a) The per-boss build page Sets fact only; tldr-* pages show no 2pc lines. | `7e6` |
| D3c | Drop "worn by 1 of 1" from one-player shares on build pages, trial tables, the Build Finder and social cards? | (a) Yes. PR 1b (`ka9.2`) ships it first; the 2pc lines follow the same rule. | `7e6` |
| D4 | Show single monster pieces? | (a) Not yet. | `7e6` |
| D3b | Tag for weapon-slot sets that are not typed Arena (the Asylum weapons)? | Arena: they enhance a weapon ability, like arena weapons. "2-piece" stays for jewellery and other 2-piece sets. | `7e6` |
| About | Accept the About sentence drafted for PR 2? | Accepted as drafted (quoted below). | `7e6` |
| D5 | Does the support model player stay the top-DPS player? | Settled by `d93` (PR #23): healer and tank top players are picked by HPS and CPM at scan time. | `761` |
| D6 | Show 2pc in archives u48-u50? | (a1) When they are next regenerated; no separate work. | `761` |
| D8 | Next surface after the live review? | Open until the live review after PR 2. Proposed: a per-trial "2-piece picks" panel (`cl7`, PR 3). | `7ah` |

D7, whether to adopt a U52 URL-scheme bundle, is decided in `byk`, not here.

- **D1-D2.** PR 1 writes the answer into CLAUDE.md (Build Identification System). Reversing either answer would
  need a per-trial identity_version, a builds.json migration on load, mundus queries for new model players and a
  URL strategy shipped at an update flip behind a per-update url_scheme.
- **D3.** Any further surface, such as trial tables or the Build Finder, is its own bead after PR 2, with its own
  tests and page-weight budget. It needs a table form of PR 2's `two_piece_set` macro, as the mythic has.
- **D3c.** One-player builds lose the mythic "worn by 1 of 1" on build pages, trial tables, the Build Finder and
  social cards (59/73/73 builds in the u48/u49/u50 renders, 30 live u51 pages), and those builds' cards get new
  file names.
- **D3b (tag).** The owner was offered "2-piece" or "Weapon" for these sets and chose neither. Every line that
  would have read "2-piece" is an Asylum weapon set (Timeless Blessing, Concentrated Force): 3/4/4 in u48/u49/u50
  and 10 in the u51 snapshot. With them tagged Arena, tags on tracked data are Arena 347/256/431 and Monster
  194/176/195 in u48/u49/u50 (u51 snapshot: Arena 461, Monster 237); lines and leader notes are unchanged. The
  only 2-piece sets typed Trial in the u51 bundle are the six Asylum weapon sets and their perfected versions.
  No stored entry wears a jewellery or other 2-piece set complete, so no stored line reads "2-piece".
- **D4: what a reader sees for the owner's examples** (`final_rule.py`; u51 snapshot, u50 in brackets). "Named"
  means a Sets-fact line or a leader note. The Gear table already links every piece the model player wears.
  - Nunatak: no Sets-fact line, no leader note and no picks-panel entry. 0 complete entries (u50: 1, on a Lucent
    Citadel tank build whose model wears no complete monster set, so it is not named) against 23 single-piece
    tank entries (u50: 19). It shows only as the Head row of the Gear table on the 6 tank pages whose model
    player wears a Nunatak head (u50: 11).
  - Symphony of Blades (healers): named on 24 of the 47 healer build pages where a player wears it complete
    (u50: 28 of 51), never as a leader. Its lines read "worn by 1 of 2" 9 times, "2 of 3" 4, no share 4, "3 of 3"
    3, "1 of 3" 2, "2 of 2" 1 and "1 of 4 · 2 wear Ozezan the Inferno" 1. On the other 23 pages another player
    wears it, but the Sets fact does not name it.
  - Baron Zaudrus (tanks): named on 13 of the 17 tank pages where it is worn complete. 11 of its 12 shares read
    "worn by 1 of N", and none has a leader note. The 6 tank pages whose model wears one Baron Zaudrus piece show
    it only in the Gear table.
  - Arena weapons: Merciless Charge is named on 215 of the 255 DPS builds where it is worn complete (197 lines,
    18 leader notes; 214 of 254 on the rendered pages, where the two-builds-one-page defect `58f` (§6.3) hides
    one such build), Crushing Wall on 62 of 138 (54 lines, 8 notes), and Grand Rejuvenation on 108 of 147
    healer builds (103 lines, 5 notes).

  So the lines name the common DPS arena weapon on most pages. For Crushing Wall and for healer and tank monster
  sets, they mostly show one player's pick per page. The trial-level view is the picks panel (D8), which also
  counts complete sets only (u50 Lucent Citadel: Symphony of Blades 3 of 16 healers, Baron Zaudrus 3 of 14
  tanks; u50's one complete Nunatak falls into "1 other set").

  The options not taken were (b) a labelled single-piece line for every role, (b2) the same line on tank pages
  only, and (c) later, in a panel or breakdown. Under (b2), 91 of 164 u51 tank pages would gain a line, most
  often for Magma Incarnate 38, Slimecraw 19, Baron Zaudrus 6 and Nunatak 6 (u50: 61 of 123; Nunatak 11). The
  same line for every role would touch 245 of 265 DPS pages (Slimecraw 191).
- **About sentence.** Accepted as drafted. PR 2 inserts it in `templates/about.html` right after "but the mythic
  is not part of what makes a build.":

  > Build pages also list the top player's complete 2-piece sets, such as a monster set's head and shoulders or
  > an arena weapon pair (a two-hander counts as both), and, when more than one player used the build, how many
  > of them wore each (a player who wore several counts for each). Like the mythic, they are not part of what
  > makes a build; a single monster piece shows only in the gear table.

  If single monster pieces are ever shown, revise the last clause.
- **D5 (settled).** PR #23 (`d93`) made `models.select_best_player` pick a build's top player as the best player
  of the build's role by HPS (healer), CPM (tank) or DPS, ties broken by DPS then name, at scan time
  (`trial_scanner.get_publishable_builds`, `BuildAnalyzer._create_common_build`); Top Builds aggregation ranks
  with `models.role_rank_key` at render time. The tracked 2pc pins do not move: build pages render the stored
  `best_player`, the merge changed no tracked data, and tldr-* pages show no 2pc lines.

  How much the pick matters (u51 snapshot, whose model players were picked by DPS before PR #23): 97/185 healer
  builds would get a different model by HPS. For tanks by CPM it is 61/164 when candidates are limited to the
  build's role (`fd_metric.py`), or 71/164 unrestricted (code-impact §10 #3). A role-metric model (role-limited,
  as for 61/164) changes the 2pc sets shown on 76 of 185 u51 healer pages and 35 of 164 tank pages (u50: 40/142
  and 14/123). Either way most support lines show one player's pick (u51: 285 of 430 healer and tank lines with
  the top-DPS model, 271 of 419 with a role-metric model). PR #23 changes which pick is shown, not how much a
  support page can say; the picks panel is what answers "what do healers wear".
- **D6.** (a1): archives gain the lines when they are next regenerated, with no separate work and no gate. `o56`
  regenerates u48-u50 after PR 2 merges (and after `3or.7` has repaired u49), so they gain the lines then. The
  options not taken were (a2) hold `o56` and `3or.7` until PR 2 merges, (b) never show lines in the archives
  frozen without them, and (c) regenerate the archives at once.
- **D8.** Start the live review after the first deploy that includes the lines. Every run re-renders every
  `/u51/` page, so all lines are live then; to see them after every trial has been rescanned once, wait about 24
  hours (indices 10-13 run only at 10:04-13:04 UTC). Review live `/u51/` build pages for all three roles (at
  least one DPS page) and the u50 Lucent Citadel picks figures (§6.6), including pages for the owner's examples:
  a healer page whose model wears Symphony of Blades, a healer page where it is worn but not named, a tank page
  with Baron Zaudrus, and a tank page whose model wears a single Nunatak head.

## 6. Pinned numbers

Measured on 2026-12-09 with `final_rule.py` and the game bundle `data/game/u51`, unless another script is
named.

**Note, 2026-12-10 (`o56`).** Every u49 figure in this document (§2, §4, §5 and the tables below) predates the
partition-28 rescan of u49 (`3or.7`). The u48 and u49 URL-contract rows in §6.4, and the prose under that table
about build-finder.html, predate `o56`'s re-render of u48-u50. The tests now pin:
- reconciliation (§6.2), u49: 2,733 entries, complete sets per entry 102/2,342/247/42, weapon sets
  2,086/222/0, Battle Axe/Maul 11;
- display (§6.3), u49: 463 builds and pages with a line, 541 lines (324/217/0), 35 leader notes, 147 2pc
  shares suppressed, 71 mythic shares suppressed;
- URL contract (§6.4): u48 507 (507) committed and rendered locs, with no left-over pages (the 149 + 15 were
  deleted); u49 523 (523) locs, 505 stored build filenames, 19 tldr names. Both now commit build-finder.html;
- u49 Warmask heads with an empty item_name: 0.

The tables are left as measured on 2026-12-09.

### 6.1 Where the numbers come from

The analysis scripts (`final_rule.py`, `dr_complete.py` and the others named in this document) and the research
reports are not in the repo. Only the owner's machine has them, in the gitignored `.omc/research/2pc-sets/`;
they are not pushed anywhere. Without them, the tests are the reference: a failing pin prints the measured
value to take, and the scripts are an optional cross-check. The tests hold the pins: PR 1 puts the 30
reference cases, the reconciliation pins (§6.2) and three identity guards (§6.5) in `tests/test_game_data.py`,
and the URL contract (§6.4) in `tests/test_page_render.py`. Later PRs add the display pins: PR 1b the
suppressed mythic shares, PR 2 the 2pc render counts and exact lines (§6.3).

### 6.2 Reconciliation (PR 1)

| Dataset | Entries | Complete sets per entry 0/1/2/3+ | Weapon sets back/front/both | Battle Axe/Maul 2pc main hands, all complete |
|---|---|---|---|---|
| fixture | 21 | 3/16/2/0 | 16/1/0 | 0 |
| u48 | 2,925 | 86/2,480/301/58 | 2,394/195/0 | 7 |
| u49 | 1,733 | 65/1,458/191/19 | 1,304/136/0 | 21 |
| u50 | 2,768 | 100/2,345/323/0 | 2,254/247/0 | 10 |
| u51 snapshot | 3,723 | 201/3,076/446/0 | 2,926/368/0 | 18 |

The last column counts Battle Axe and Maul main hands of a 2pc set with an absent off hand (§4.1).

### 6.3 Display (PR 2)

Counted over every stored build: here with `final_rule.py` (leader notes with `leader_merge.py`, below). PR 2's
render tests count the same way through its `two_piece_share` filter and pin the archive figures for builds
with a line, lines, leader notes and suppressed 2pc shares. The tags follow the D3b answer.

| Dataset | Builds | With a line (dps/healer/tank) | Lines (Arena/Monster/2-piece) | Max per page | Leader notes | One-player builds | 2pc shares suppressed | Mythic shares suppressed |
|---|---|---|---|---|---|---|---|---|
| fixture | 8 | 6 (3/1/2) | 7 (6/1/0) | 2 | 0 | 0 | 0 | 0 |
| u48 | 489 | 453 (274/120/59) | 541 (347/194/0) | 3 | 39 | 95 | 99 | 59 |
| u49 | 404 | 369 (171/115/83) | 432 (256/176/0) | 3 | 18 | 140 | 143 | 73 |
| u50 | 545 | 505 (277/142/86) | 626 (431/195/0) | 2 | 22 | 154 | 175 | 73 |
| u51 snapshot | 614 | 558 (258/181/119) | 698 (461/237/0) | 2 | 37 | 78 | 86 | 30 |

Leader notes follow the §4.3 rule (`leader_merge.py`). On the rendered trial build pages (not tldr-*), the
two-builds-one-page defect (`58f`) puts two builds on one page 3 times in u48-u50 and once in the snapshot, and
each such page shows the build written last. Per page: 453/368/503 pages with an `li.set-2pc-item` and 541/431/624
`li.set-2pc-item` in u48/u49/u50 (u51 snapshot 557 and 697). Leader notes and suppressed shares are the same on
both bases (`per_page.py`).

Exact lines:

- **u50 Ossein Cage › Jynorah and Skorkhif.** Page
  `ossein-cage-jynorah-and-skorkhif-herald-soldier-x-perfected-slivers-of-the-null-arca-spattering-disjunction.html`:
  "Crushing Wall ... worn by 8 of 22 · 13 wear Merciless Charge".
- **u48 Rockgrove › Oaxiltso healer.** Build `green-resto-siphon-perfected-pillagers-profit-spell-power-cure`, 7
  players: "Archdruid Devyric ... worn by 1 of 7 · 3 wear Nazaray". Nazaray and Ozezan the Inferno tie at 3, and
  alphabetical order picks Nazaray. u48 has 3 such rival ties; the other two are HoF healers.
- **u48 Sanctum Ophidia › Ozara.** "Crushing Wall ... worn by 1 of 5 · 4 wear Merciless Charge". The model also
  wore Merciless Charge in another entry and is not counted in the 4.

### 6.4 URL contract (PR 1)

| Archive | Sitemap locs (distinct) | Rendered locs (distinct) | Stored build filenames (distinct) | Aggregated builds (distinct tldr names) | Committed build/tldr pages the render does not produce |
|---|---|---|---|---|---|
| u48 | 506 (506) | 507 | 489 (489) | 20 (20) | 149 + 15 (left over from earlier renders; not in the sitemap) |
| u49 | 421 (420) | 422 (421) | 404 (403) | 20 (18) | 0 |
| u50 | 563 (561) | 563 (561) | 545 (543) | 20 (19) | 0 |

The test render runs `generate_all_pages`, which writes build-finder.html before `generate_sitemap`. That gives
u50 its committed 561 distinct locs, and gives u48 and u49 one loc their committed sitemaps lack (rendered 507
and 421 distinct): they were frozen before the Build Finder existed and commit no build-finder.html.
`fd_sitemap.py` calls `generate_sitemap` alone and so misses build-finder.html (u50 560); the test pins the
extra loc instead. It compares `html.unescape`'d locs, so the XML escaping `generate_sitemap` has applied to
`<loc>` since PR #24 does not affect it. It also checks that every update marked archived in
`data/update_config.json` is in `ARCHIVES` (`tests/test_page_render.py`) and has a committed sitemap.

### 6.5 Identity invariants (PR 1)

Both are 0 in the fixture, u48, u49, u50 and the u51 snapshot (`sig_invariant.py` checks the wider
`max_equip < 5`, which includes `max_equip` 2):

- stored `CommonBuild.sets` entries that name a set with `max_equip` 2;
- stored entries whose `sets_equipped` gives such a set 4 or more pieces.

The guard keys on `max_equip` 2, not < 5, which would also fail on a legitimate signature of the four-piece
Armor of the Code or of a 3-piece set worn on both bars (the u51 catalogue has 15 sets with `max_equip` 3 and 1
with 4; 0 such signatures today).

Slug recompute from gear (`slug_from_gear.py`): 0 of 7,447 tracked entries differ (0 of 3,723 in the u51
snapshot), and the recomputed `sets_equipped` equals the stored one for all 7,447. Every one of the 7,447 tracked
entries carries `sets_equipped`. The same test recomputes each entry's signature sets with
`BuildAnalyzer.signature_sets`: none names a `max_equip`-2 set. With `BuildAnalyzer.MINIMUM_SET_PIECES` lowered
from 4 to 2, those of 58 u48 and 19 u49 entries would, while every slug stayed the same.

The scan test uses no stored data: 5 DPS, 2 healers and 2 tanks who differ only in their complete 2pc sets,
beside 5 DPS of another build who all wear the same ones, publish as one build per role at exactly its
threshold.

### 6.6 Picks panel (u50 Lucent Citadel)

Reference figures for D8; nothing renders them yet. Each entry counts in its own role, and players are counted
once (`picks_panel.py`).

| Row | Players | Monster | Weapon |
|---|---|---|---|
| Healers | 16 | Ozezan the Inferno 9 · The Blind 4 · Nazaray 3 · Symphony of Blades 3 (none without) | Grand Rejuvenation 13 · Crushing Wall 1 · Spectral Cloak 1 (3 without) |
| Tanks | 14 | Archdruid Devyric 3 · Baron Zaudrus 3 · Lord Warden 1 · Nazaray 1 · 1 other (8 without) | Crushing Wall 4 · Merciless Charge 3 · Spectral Cloak 1 · Void Bash 1 (6 without) |
| DPS, bosses | 63 | (not shown) | Merciless Charge 53 · Crushing Wall 11 · Titanic Cleave 1 |
| DPS, trash | 28 | (not shown) | Merciless Charge 17 · Crushing Wall 12 · Thunderous Volley 2 |

### 6.7 When the pins move

- Rewriting a tracked builds.json moves its pins. `3or.7`, the u49 repair, is the known case: its PR updates the
  u49 pins in the tests of PR 1, PR 1b and PR 2. Take the new values from the failing pins; with the research
  folder (§6.1), cross-check them with §6.8.
- Regenerating an archive (`o56`) moves its URL-contract pins: the u48 and u49 renders commit build-finder.html,
  which removes their pinned extra loc, and `o56`'s plan deletes u48's left-over pages, which changes the pinned
  149 + 15.
- Freezing a new archive adds its pins in the freeze commit (`docs/UPDATE_FLIP.md` §2).
- A new game bundle does not move the helper pins: they load the u51 bundle explicitly, because `GameData.load`
  falls back to the newest imported bundle for u48-u50. The identity guards hold no pins; they match set names
  against every imported bundle. PR 1b's and PR 2's render pins follow the newest bundle (the archive renders
  load it for mythic and 2pc detection), so the import PR updates them.

### 6.8 Reproduce

This needs the research folder at `.omc/research/2pc-sets/`, which only the owner has (§6.1). Run from the
repository root, with the repo's requirements installed. `-I` because a downloaded builds.json is untrusted
data. The u51 figures in this document come from the snapshot of 2026-12-09, which the research folder keeps
as `snapshot-u51-2026-12-09/builds.json`. Its model players were picked by DPS before PR #23 (§5, D5), so a
fresh download of `https://esobuild.com/u51/builds.json` gives today's u51, whose figures differ.

```bash
S=.omc/research/2pc-sets/scripts
R=.omc/research/2pc-sets/review
U51=.omc/research/2pc-sets/snapshot-u51-2026-12-09/builds.json   # or a fresh download (other figures)
DATA="fixture=tests/fixtures/u51_sample_builds.json u48=output/u48/builds.json u49=output/u49/builds.json"
DATA="$DATA u50=output/u50/builds.json u51=$U51"
python3 -I $S/final_rule.py $S data/game/u51/sets.json $DATA
python3 -I $S/sig_invariant.py data/game/u51/sets.json $DATA
python3 -I $S/axe_maul_all.py data/game/u51/sets.json $DATA
python3 -I $S/picks_panel.py $S data/game/u51/sets.json output/u50/builds.json Lucent
python3 -I $S/fd_sitemap.py "$PWD" /tmp/fd u48 u49 u50
python3 -I $S/fd_files_reverse.py "$PWD" u48 u49 u50
python3 -I $S/fd_tldr.py "$PWD" u48 u49 u50
python3 -I $R/merge/leader_merge.py $S data/game/u51/sets.json $DATA
python3 -I $R/verify-correctness/per_page.py "$PWD" $S data/game/u51/sets.json $DATA
python3 -I $R/verify-correctness/slug_from_gear.py "$PWD" $DATA
```

`final_rule.py`'s leader block predates §4.3: it gates on every role, counts the model's other entries, and
shows the gating count as K. Its note counts match `leader_merge.py` on tracked data (39/18/22), but its K
does not on three pages: u48 Aetherian Archive › The Mage (6; §4.3 gives 7), u48 Sanctum Ophidia › Ozara (5;
pinned 4) and u49 Ossein Cage › Overfiend Kazpian (9; 10). It also gives 38 notes, not 37, for the u51 snapshot.
Use `leader_merge.py` for leader-note pins, and change `final_rule.py`'s leader block to §4.3 before comparing
it with a render, as PR 2's description must.
