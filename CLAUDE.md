# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

ESO Build-O-Rama is a static site generator that analyzes top-performing Elder Scrolls Online trial builds from ESO Logs. It scans leaderboard data, identifies common build patterns among elite players, and generates HTML pages showcasing these builds with full gear, abilities, and performance metrics.

**Live Site**: [esobuild.com](https://esobuild.com)

## Core Commands

### Development

```bash
# Scan specific trial by ID
python -m src.eso_build_o_rama.main --trial-id 15  # Rockgrove

# Scan specific trial by name
python -m src.eso_build_o_rama.main --trial "Dreadsail Reef"

# Scan all trials (production mode)
python -m src.eso_build_o_rama.main

# Test mode (first trial only)
python -m src.eso_build_o_rama.main --test
```

### Testing

```bash
# Serve locally
cd output-dev && python3 -m http.server 8080

# Run deployment checks (REQUIRED before merging to main)
./scripts/pre-merge-check.sh output-dev     # output-dev/<current update>/ plus the root pages; PYTHON=python3.14 to pick the interpreter
python3 scripts/deployment_check.py output-dev     # or an update directory, e.g. output/u50

# Test API client
python tests/test_api_client.py
python tests/test_build_analysis.py
```

### GitHub Actions

```bash
# Trigger specific trial manually
gh workflow run "Generate ESO Builds (Staggered)" -f trial_id=15

# Check workflow status
gh run list --workflow="Generate ESO Builds (Staggered)" --limit 5

# View logs
gh run view <run_id> --log
```

## Architecture

### Data Flow Pipeline

1. **Fetch Rankings**: Take the 12 top-ranked reports per trial: the fastest runs of the trial's final boss (`fightRankings`, metric speed, in the update's partition)
2. **Download Reports**: Fetch full report data for each ranked log
3. **Parse Player Data**: Extract gear, abilities, performance metrics
4. **Detect Subclasses**: Analyze ability usage to identify skill lines (top 3)
5. **Identify Gear Sets**: Parse equipped items to find 5-piece/2-piece sets
6. **Query Mundus Stones**: Use per-player buff queries with sourceID filtering
7. **Build Consolidation**: Group identical builds across reports, count occurrences
8. **Apply Thresholds**: Filter builds by role-based minimums (5+ entries for DPS, 2+ for tank/healer)
9. **Persist Data**: Save to `builds.json` with incremental updates
10. **Generate HTML**: Render Jinja2 templates with responsive design
11. **Deploy**: GitHub Actions pushes to GitHub Pages

### Key Architecture Patterns

**Build Identification System**:
- Build uniqueness determined by: 3 sorted subclasses + 2 sorted gear sets
- Build slug format: `subclass1-subclass2-subclass3-set1-set2`
- Normalization: lowercase, no spaces, no apostrophes
- Example: `ardent-ass-herald-deadly-strike-perfected-ansuuls-torment`
- Complete 2-piece sets (`GameData.complete_two_piece_sets`, such as a monster head and shoulders or an arena weapon pair) are display-only attributes, like the mythic: never part of the slug, page filenames, the (trial, boss, slug) consolidation key, thresholds or the Top Builds key, for any role. Guards in `tests/test_game_data.py`: slugs and signature sets recomputed from stored gear, the stored signature sets, and a scan of players who differ only in their 2-piece sets (one build, which passes its threshold); in `tests/test_page_render.py`: the archive URL contract (sitemaps, page names, Top Builds pages). Decision record, rule and pins: `docs/COMPLETE_2PC_SETS_PLAN.md`

**Build Consolidation Algorithm**:
- Group all players by (trial, boss, build_slug)
- Thresholds compare `count`, the build's entries: one per player per fight, so a character who used the build in several reports counts each time (a character is deduplicated only within one fight). `report_count` and the number of distinct players are shown on pages (the `unique_players` field is set only for aggregated Top Builds), not used for thresholds
- If no DPS build for a fight reaches 5 entries, the DPS builds with the most entries are published anyway
- Healer/tank fallback: when a fight's published builds have fewer than 2 healer (or tank) entries, up to two players of that role are added as single-entry builds, taken from the highest-ranked report that has a player in that role whose build the fight does not already list, strongest first by the role's metric, never reusing a build slug; their sets use the normal 4+ piece rule
- Lucent Citadel's Defense Prism counts once per report
- Model player (`best_player`): the build's role is its highest-DPS player's role; the model player is the player in that role with the highest primary metric (DPS for DPS, HPS for healers, CPM for tanks), ties broken by DPS then name
- Preserve mundus stone from another instance of the same character in the same report

**Subclass Detection** (`subclass_analyzer.py`, `game_data.py`):
- Resolve each slotted ability by its game ability id in the imported game data (`data/game/<update>/abilities.json`)
- Scribed skills arrive with ESO Logs pseudo-ids (1000+); their grimoire icon stem identifies a non-class line
- Legacy name matching (`SKILL_LINE_ABILITIES`) is only a last resort for abilities the tables do not know
- Bars often show only 1-2 class lines; the rest are padded from the player's class-native lines and recorded in `subclasses_padded` so pages can mark them
- Normalize to abbreviated names (e.g., "Ardent Flame" → "Ardent")

**Mundus Stone Detection**:
- Query Buffs table with `sourceID` filtering (per-player)
- Match buff ability IDs against known mundus IDs (13940-13985)
- Verify high uptime (mundus buffs persist throughout fight)
- Map ability ID to mundus name

### Module Structure

**Core Orchestration**:
- `main.py` - Application entry point, CLI argument handling, branch detection
- `trial_scanner.py` - Coordinates scanning across multiple bosses per trial
- `data_store.py` - Manages `builds.json` persistence and incremental updates

**Data Processing**:
- `api_client.py` - ESO Logs OAuth + GraphQL client with rate limiting (no response cache)
- `data_parser.py` - Parses API responses into PlayerBuild objects
- `build_analyzer.py` - Groups each fight's players into builds (consolidation and thresholds are in `trial_scanner.get_publishable_builds`)
- `subclass_analyzer.py` - Detects skill lines from ability usage patterns

**Output Generation**:
- `page_generator.py` - Renders Jinja2 templates, generates sitemap/robots.txt
- `social_cards.py` - Draws each page's Open Graph / Twitter card (1200x630 PNG) from the page's own data
- `csv_exporter.py` - Exports build data to CSV format

**Data Models** (`models.py`):
- `PlayerBuild` - Individual player's build in a specific fight
- `CommonBuild` - Build appearing multiple times across reports
- `GearPiece` - Individual equipment piece with traits/enchants
- `TrialReport` - Container for trial/boss data and all associated builds

## Branch Strategy

### Critical Branch Behavior

**Main Branch** (`main`):
- Production code only
- Outputs to `output/` directory
- Deploys from the hourly cron (:04 UTC) or a manual workflow dispatch; a push or merge alone deploys nothing
- Deploys to esobuild.com via GitHub Pages
- `output/` tracks the frozen archives (u48-u50, each with its own `static/icons`) and the four root files; the current update (u51) is built by CI and is not tracked

**Development Branch** (`develop`):
- Active development branch
- Outputs to `output-dev/` directory (gitignored)
- Does NOT trigger the deploy workflow; a pull request from it to main runs only the test suite (`.github/workflows/tests.yml`)
- Safe for local testing
- Use this for all development work

### Pre-Merge Requirements

**BEFORE merging ANY branch to main**, you MUST:

1. Generate test build: `python3 -m src.eso_build_o_rama.main --trial-id 1`
2. Run deployment check: `./scripts/pre-merge-check.sh output-dev` (checks the current update's directory and the root pages)
3. All checks must pass (exit code 0)
4. Only then merge: `git checkout main && git merge develop`

**Deployment checks validate**:
- Home page loads with trial content
- Trial pages have bosses and builds
- Build pages have player info
- Build pages have a Mundus field (an "Unknown" mundus is a warning, not a failure: some model players have none recorded; Unknown on more than 80% of one trial's build pages (at least 5) fails the check, since that looks like broken mundus detection)
- No missing ability icons

### Workflow Protection

The application includes multiple safety checks:
- Main entry point (`main.py`) detects current branch
- Exits with error if develop branch detected in GitHub Actions environment
- The deploy workflow has no push trigger: it runs only from the hourly cron and manual dispatch, on main. `tests.yml` runs the test suite on Python 3.13 for pull requests and pushes to main, and deploys nothing
- Branch-specific output directories prevent accidental overwrites

## API Integration Details

### ESO Logs GraphQL API

**Authentication**: OAuth 2.0 with environment variables:
```bash
export ESOLOGS_ID="your_client_id"
export ESOLOGS_SECRET="your_client_secret"
```

**Primary Queries**:
- `worldData.zones` - Trial and encounter metadata (IDs, names)
- `worldData.encounter.fightRankings(metric: speed, partition)` - Top-ranked (fastest) reports of each trial's final boss
- `characterRankings(metric: dps, partition)` - Fallback only, when `fightRankings` returns nothing
- `reportData.report` - Full report with fight data
- `reportData.report.table(dataType: Summary)` - Player performance and gear
- `reportData.report.table(dataType: Buffs, sourceID: X)` - Per-player buff uptime

**Rate Limiting Strategy**:
- API limit: 3,600 points/hour (each scan logs `rateLimitData.limitPerHour` at start)
- Report queries: 5-10 points each
- Minimum request delay: 0.5 seconds between calls (`DEFAULT_MIN_REQUEST_DELAY`)
- HTTP 429: up to 3 attempts, waiting 120 s and then 240 s
- Typical scan: ~200-350 points per trial (about 5-10% of the hourly limit); a full 14-trial scan (~3,400 or more) can use up the hourly limit (see `docs/UPDATE_FLIP.md`)

There is no response cache (removed in Oct 2025, see `docs/CACHE_REMOVAL.md`): every run queries ESO Logs afresh, and `main.py` has no cache flags.

## Configuration Files

**data/update_config.json**:
- `current_update` is what the cron generates; `active_update` is where the root redirect points
- Every update carries its ESO Logs ranking `partition`; never flip without one
- Switching updates: follow `docs/UPDATE_FLIP.md` (freeze the outgoing update first)
- An archived update may carry `ended` (`YYYY-MM-DD`, the day its successor launched on PC); its pages show that date, not the last scan time

**data/trials.json**:
- List of trials with IDs, names, abbreviations
- Maps trial IDs to ESO Logs zone IDs

**data/trial_bosses.json**:
- Maps trial names to boss encounters in order
- Used for page navigation and build grouping

**data/game/<update>/** (abilities, skill_lines, mundus, sets, manifest):
- Game tables imported from the ESO Log Tail asset bundle; see `docs/GAME_ASSET_BUNDLE.md`
- Import with `python scripts/import_game_assets.py <release-tag>`; the repo ignores `*.json`, so new tables need `git add -f`
- Icons live in `static/icons/` and are imported add-or-update only; never delete the site-authored `gp_class_*`, `abilityframe64_up`, `ridingskill_ready`
- Build pages load `static/icons/` from their own update directory. Each update's `static/` publishes only what its pages and its `builds.json` `ability_icon`s use: `PageGenerator` copies the repo `static/` except `social-backgrounds/`, then `main.py` (every run) and `scripts/regenerate_archive.py` (every re-render) prune the rest (`src/eso_build_o_rama/static_prune.py`), so an icon import is live for the current update on the next run. An archive's copy changes only when it is re-rendered or pruned (`python3 -m src.eso_build_o_rama.static_prune <prefix>`, a dry run without `--apply`); u50 and u49 were pruned in December 2026; u48 still holds a full copy (`NOT_YET_PRUNED` in `tests/test_archives.py`, which holds every other archive to exactly what it uses). There is no root copy: `output/static/` was deleted in December 2026 because no page loaded it, so `/static/icons/*` returns 404

**.github/workflows/generate-builds.yml**:
- Staggered schedule: one trial per hour, trial index = UTC hour % 14
- Aetherian Archive to Rockgrove (indices 0-9) update twice a day; Dreadsail Reef, Sanity's Edge, Lucent Citadel and Ossein Cage (10-13) once a day
- Includes backup/restore logic for builds.json

## Deployment System

### GitHub Actions Staggered Schedule

The workflow runs every hour at :04 UTC (runs often start 10-50 minutes later). The trial index is the UTC hour % 14, so indices 0-9 run twice a day and 10-13 once:

```
Index 0  (00:04 and 14:04 UTC) → Aetherian Archive
Index 1  (01:04 and 15:04 UTC) → Hel Ra Citadel
Index 2  (02:04 and 16:04 UTC) → Sanctum Ophidia
Index 3  (03:04 and 17:04 UTC) → Maw of Lorkhaj
Index 4  (04:04 and 18:04 UTC) → Halls of Fabrication
Index 5  (05:04 and 19:04 UTC) → Asylum Sanctorium
Index 6  (06:04 and 20:04 UTC) → Cloudrest
Index 7  (07:04 and 21:04 UTC) → Sunspire
Index 8  (08:04 and 22:04 UTC) → Kyne's Aegis
Index 9  (09:04 and 23:04 UTC) → Rockgrove
Index 10 (10:04 UTC only) → Dreadsail Reef
Index 11 (11:04 UTC only) → Sanity's Edge
Index 12 (12:04 UTC only) → Lucent Citadel
Index 13 (13:04 UTC only) → Ossein Cage
```

### Workflow Steps

1. Calculate trial index from current UTC hour
2. Download existing `builds.json` from live site and validate it (a JSON object whose `trials` is an object). If the download failed or the downloaded file is invalid, restore it from the newest `builds-json-<prefix>` artifact of the last 5 successful runs on main; if that fails too, the run stops before the scan and the live site stays as it was. GitHub runs `run:` scripts with `bash -e`, so the validation's `python3` is an `if` condition: a bare failing command would end the step before it records `is_valid`, and the restore would never run. A file missing after a reported download still fails the step, with no restore (curl writes the file even for an empty body, so this should not happen)
3. Create a timestamped backup in `$RUNNER_TEMP/builds-json-backups/`, never under `output/` (everything in `output/` is uploaded to GitHub Pages). The scan step exports that path as `BUILDS_BACKUP_DIR`, so the scan's own fallback for a corrupt `builds.json` (`DataStore.load_from_backup`) finds the backup
4. Run scan for determined trial. If the scan fails, the scan step copies the backup over `builds.json` and fails the run; no later step runs, so nothing is deployed and the live site stays as it was
5. Validate builds.json structure and content
6. Minify every published `output/<prefix>/builds.json` (`scripts/publish_transforms.py`, standard library only, every mode including `deploy_only`): compact JSON, the same value and key order, about half the bytes. Committed copies stay pretty-printed; the `builds-json-<prefix>` recovery artifact is uploaded before this step. A file that is not valid JSON is left unchanged and stops the run
7. Check the site before deploy (`scripts/predeploy_guard.py`, standard library only): fail if the root page does not redirect to the active update's index.html, or if the generated update lacks its index, sitemap, builds.json or a file for any sitemap URL. A failure leaves the live site as it was; missing social cards only warn. One build page that fails to render is still listed in the sitemap, so the guard blocks every deploy until it is fixed; this is on purpose, so the live site keeps its last good version. `deploy_only` is refused while `active_update` is the current update (its pages are never committed); see `scripts/README.md`. In every mode it also computes the exact size of the tar upload-pages-artifact builds from `output/`: a warning from 850 MB, and the deploy is refused above 1,000,000,000 bytes (GitHub Pages' 1 GB site limit). `tests/test_published_size.py` projects that size for the committed tree plus a current update, so a freeze or flip commit that would go over fails the suite before any deploy does; see "Published size" in `scripts/README.md`
8. Upload artifact to GitHub Pages
9. Deploy to production. Both deploy attempts set deploy-pages' `timeout` to 600000 ms, the most it allows (GitHub Pages also stops a deployment at 10 minutes). Pages syncs slowly on the first deploy of each new commit (563 s for the u48-u50 re-render, 339 s for re-encoding four builds.json files, 239 s for deleting 1,888 files); later runs of the same commit take seconds. Split a change that rewrites or deletes most published files across deploys

**Important**: Step 4 also draws every page's social card into the update's `cards/` (about 650 cards, ~25 s, ~50 MB), and prunes the update's `static/` to the files its pages and `builds.json` use (about 1,600 of the 1,900 copied files go). No later step may put files into `static/` (`tests/test_deploy_workflow.py`). Cards are not committed for the current update; frozen archives commit theirs with the pages.

## Key Data Models

### PlayerBuild

Individual player's build in a specific fight.

**Critical Fields**:
- `character_name`, `account_name` - Player identity
- `player_id` - API source ID for buff queries
- `class_name`, `role` - Character class and role
- `dps` - Damage per second (preserved through analysis)
- `gear` - List of GearPiece objects with traits/enchants
- `abilities_bar1`, `abilities_bar2` - Two skill bars with abilities
- `subclasses` - List of 3 detected skill lines
- `sets_equipped` - Dictionary of set names to piece counts
- `mundus` - Mundus stone name
- `report_code`, `fight_id` - Link back to source ESO Logs report

**Key Methods**:
- `get_build_slug()` - Generates normalized build identifier
- `get_top_two_sets()` - Returns the two sets with most pieces equipped

### CommonBuild

Build appearing multiple times across reports.

**Critical Fields**:
- `build_slug` - Normalized identifier (subclasses + sets)
- `subclasses` - List of 3 skill lines
- `sets` - List of gear set names
- `count` - Entries: one per player per fight (what thresholds compare)
- `report_count` - Distinct reports (shown on pages, not used for thresholds)
- `best_player` - Model player: highest primary metric for the build's role (DPS, HPS for healers, CPM for tanks)
- `all_players` - List of all PlayerBuild instances

**Key Methods**:
- `get_display_name()` - Human-readable name with sorted subclasses
- `get_sorted_sets()` - Alphabetically sorted set list
- `meets_threshold()` - Role-based check on `count` (5+ DPS, 2+ tank/healer)

## Trial Reference

| ID | Trial Name                | Abbreviation |
|----|---------------------------|--------------|
| 1  | Aetherian Archive         | AA           |
| 2  | Hel Ra Citadel           | HRC          |
| 3  | Sanctum Ophidia          | SO           |
| 5  | Maw of Lorkhaj           | MoL          |
| 6  | The Halls of Fabrication | HoF          |
| 7  | Asylum Sanctorium        | AS           |
| 8  | Cloudrest                | CR           |
| 12 | Sunspire                 | SS           |
| 14 | Kyne's Aegis             | KA           |
| 15 | Rockgrove                | RG           |
| 16 | Dreadsail Reef           | DSR          |
| 17 | Sanity's Edge            | SE           |
| 18 | Lucent Citadel           | LC           |
| 19 | Ossein Cage              | OC           |

## Troubleshooting

### No Publishable Builds Found

Expected behavior for older trials with diverse meta. Top players may use varied builds that don't meet the 5+/2+ occurrence threshold. These trials won't appear on the index page until enough common patterns emerge.

### Rate Limit Errors

Solutions:
- Increase `min_request_delay` in APIClient initialization (default: 0.5s)
- Wait 2-3 minutes between manual workflow triggers
- Let automated schedule handle timing naturally

### GitHub Actions Run Ordering

The workflow declares a `concurrency` group with `cancel-in-progress: false`, so runs never overlap. A manual dispatch that arrives while a run is active waits in the pending slot and starts when that run finishes. This matters because every run downloads builds.json from the live site at start; serialising runs is what stops a later starter from publishing stale data. GitHub holds only one pending run per group, so dispatching twice while a run is active cancels the first pending dispatch in favour of the second.

### Deploy Step Fails With "No artifacts named github-pages"

GitHub's artifact listing can lag seconds to about a minute behind the upload step, and `actions/deploy-pages` looks the artifact up once with no retry (upstream issue actions/deploy-pages#451). The workflow therefore waits before the first deploy attempt and retries once after a longer wait. If both attempts fail, do not re-run the job: re-running uploads a second `github-pages` artifact to the same run and the lookup then fails with "Multiple artifacts named github-pages". The next scheduled run is the recovery path; a failed deploy only costs that one trial's scan.

### Template Changes Not Appearing

CDN caching on esobuild.com has 10-minute TTL (max-age=600). To see changes immediately:
- Hard refresh browser (Cmd/Ctrl + Shift + R)
- Wait 10 minutes for CDN cache expiration
- Check deployment completed successfully in GitHub Actions
- Archived update pages (`output/uNN/`) pick up template changes only when re-rendered with `scripts/regenerate_archive.py`; see "Archived Updates Are Frozen"

### Mundus Showing Unknown

Indicates player had no mundus active during fight or data parsing issue. Verify on ESO Logs directly and check application logs for buff query issues.

## Critical Implementation Notes

### DPS Preservation

DPS values MUST be preserved on every player throughout the analysis pipeline, even though each CommonBuild's model player (`best_player`) is chosen by the role's primary metric (DPS for DPS, HPS for healers, CPM for tanks). Any code that modifies PlayerBuild objects must preserve the `dps` field.

### Build Consolidation Timing

Builds are NOT filtered by threshold during initial analysis. The `BuildAnalyzer` returns ALL builds from a fight, then `TrialScanner.get_publishable_builds()` consolidates them across reports and applies the thresholds only after consolidation. This allows builds to accumulate occurrences across reports before being evaluated.

### Mundus Detection Requirements

Mundus stone detection requires `sourceID` filtering in buff queries. Without per-player filtering, all mundus stones from all players appear in results. The `api_client.py` must use:
```graphql
table(dataType: Buffs, sourceID: $playerID)
```

### Branch Safety Checks

Multiple layers prevent accidental production deployment from develop:
1. The deploy workflow runs only from the cron and manual dispatch on main (no push trigger), and only main may deploy to the github-pages environment; `tests.yml` only runs the test suite
2. `main.py` checks git branch and exits in CI if develop detected
3. Output directory differs by branch (output/ vs output-dev/)
4. Pre-merge checks enforce validation before merging

## SEO and Social Features

### Page Titles

Each rendered build page has a title of its own. `PageGenerator._get_page_title` names the skill lines (short names, as the trial tables show them), the role, the trial › boss and then the signature sets: "Curative / Herald / Soldier Healer - Sanity's Edge › Spiral Descender: Perfected Pillager's Profit + Spell Power Cure". Top Builds pages say "Top Builds" instead of the trial and boss.
- The sets come last because search results and link previews often show only the first 60-70 characters.
- A page's filename is normally built from the same skill lines and sets within one trial and boss, so different page files get different titles. `tests/test_page_titles.py` checks that no two build pages in renders of the fixture or u48-u50 share a title.
- `<title>` adds " | ESO Build Guide", og:title adds " | ESO Build", and twitter:title uses the bare title.
- The archives u48-u50 were re-rendered with these titles in December 2026, and `tests/test_archives.py` holds every committed archive to unique titles. An archive keeps the titles of its last render (see "Archived Updates Are Frozen").

### Structured Data

All pages include JSON-LD structured data:
- **Home page**: WebSite schema with Elder Scrolls Online context
- **Trial pages**: BreadcrumbList for navigation hierarchy
- **Build pages**: HowTo schema with gear/ability steps + BreadcrumbList

### Social Cards (Open Graph / Twitter images)

Every page has its own card, drawn by `social_cards.py` while the pages are generated (design: `docs/visual_design.md`, "Social cards"):
- **Build pages**: skill lines, role and class, class masteries when seen, trial › boss (Top Builds pages: the trials), sets and mythic, the model player's metric (DPS/HPS/CPM), handle and popularity
- **Trial pages**: build and boss counts, the encounters, and the most common DPS build with the bosses it leads on
- **Home, Top Builds, Build Finder, About, Updates**: title, counts, one line about the page; the root router uses the site card, which is also the fallback when a card cannot be drawn
- Top Builds pages and cards count each player and report once (`CommonBuild.unique_players`, distinct `report_count`); the builds are still ranked by `count`, their entries summed over every boss
- Frequency cells on trial pages and Top Builds (`frequency` filter, `m.frequency`) lead with entries, the tables' sort key, when a player has several ("48 entries", "32 players", "12 reports"). The Build Finder is grouped by trial (newest first), boss (Trash Builds last) and role, with metric descending within each group, and builds its own cell from the same numbers ("48 entries" over "32 players / 12 reports"). Every count of players (tables, cards, meta lines, the mythic and 2-piece "worn by N of M", Top Builds totals) uses `models.countable_players`: a stored list shorter than `count` is not counted, and a `count` of 0 means the list's length
- Light theme, the site's colour tokens, bundled Inter fonts (`src/eso_build_o_rama/fonts/`, SIL OFL); art from `static/social-backgrounds/` (trial pictures with the crest watermark are cut from its clear right part; the folder is not copied into the output), and for About `static/banners/about_banner.png`
- Written to `output/uNN/cards/<page>-<hash>.png` (pruning after a full run deletes only such files that no page on disk links to); the hash covers the card's content and `CARD_STYLE`, so a changed card gets a new URL (Discord and others cache by URL and ignore query strings). Bump `CARD_STYLE` when the design changes. `prune_social_cards()` deletes superseded cards after a full run
- URLs are absolute (`https://esobuild.com/uNN/cards/...`); `og:image:alt` and the build pages' descriptions are generated with the card, and use the role's own metric
- `PageGenerator(write_cards=False)` gives pages their card URLs without drawing (the test renders of whole archives use it)

### Sitemap and Robots.txt

Automatically generated on every build:
- `sitemap.xml` - All pages with last modified dates, priorities
- `robots.txt` - Allows all crawlers, points to sitemap, excludes cache/

### Missing Pages (404.html)

`PageGenerator.generate_404_page()` writes `output/404.html` (the site root) in both `main.py` root-page blocks; `scripts/regenerate_archive.py` does not. Never commit or hand-edit it (gitignored). GitHub Pages serves it with HTTP 404 at the missing path, so every link in it is root-relative. Its script sends a dead `/uNN/{trial}-{boss}-{slug}.html` to that update's trial page `#boss`, `/uNN/tldr-*.html` to Top Builds, a dead trial page to the update's home page, and a legacy root page to its `/u48/` copy (else the active update). The map is built at render time from the generator's file name helpers, `trials.json`, `trial_bosses.json` plus Trash Builds, and the files under `output/<prefix>/`: it redirects only to pages that exist, only ever up the hierarchy, never to `/`, and never for non-`.html` paths (`/uNN/builds.json` stays a plain 404 for the workflow's bootstrap). noindex; not in any sitemap. A `deploy_only` run publishes without it (`predeploy_guard.py` warns). Tests: `tests/test_404_page.py` (runs the page's own script with node).

## UI and Templates

Design system, tokens and components: `docs/visual_design.md`. Accessibility rules: `docs/accessibility.md`. Contrast ratios (with the script that computes them): `docs/color_contrast_verification.md`.

### Template Layout

- `templates/base.html` holds the design tokens and all shared CSS in one inline `<style>`. Page-only rules go in each template's `{% block page_styles %}`.
- `templates/_macros.html` holds the shared markup: `role_icon`, `breadcrumb`, `build_name`, `padded_line`, `set_list`, `mythic`, `two_piece_set`, `player_cell`, `frequency` and `ext_link`. Import it with `{% import "_macros.html" as m %}`.
- `router.html`, `updates_directory.html` and `404.html` are standalone and carry their own copy of the tokens.

### Display Helpers

Templates use these helpers instead of formatting raw data themselves:
- **Filters** (`page_generator.py`):
  - `mythic_set(player)`: the mythic name, or None.
  - `mythic_share(build)`: `{name, worn_by, total}`. `total` is `share_total(build)`, so `worn_by`/`total` are None for aggregated builds, an empty player list, one shorter than `count`, or a build with fewer than 2 different players (the one-player rule: no "worn by 1 of 1" on build pages, trial tables, the Build Finder or cards); templates must not compute their own count.
  - `two_piece_share(build)`: the build page Sets fact's 2-piece lines, one `{name, kind, worn_by, total, leader_name, leader_worn_by}` per complete 2-piece set of the model player (`GameData.complete_two_piece_sets`, in its order: Monster, Arena, 2-piece, then name), leaving out a set already listed as a signature set. `[]` for aggregated (Top Builds) builds and without game data. Counted as `mythic_share` counts: players once by `identity_key`, a player wearing the set complete in any entry, `total` from `share_total` (so counts and leader are None for one-player builds and lists that cannot be counted). `leader_name` is the rival (a set the model's own entry does not wear) that most other players in the model's role wear complete in the same slots, shown only when that count exceeds `worn_by` (ties: first name alphabetically), and `leader_worn_by` counts every other player of the build who wears it ("· 13 wear Merciless Charge"; rule: `docs/COMPLETE_2PC_SETS_PLAN.md` §4.3). It never raises: an error logs one ERROR naming the page and gives `[]`, so the page is still written. Only the build page Sets fact shows the lines (`m.set_list(..., two_piece=...)`).
  - `frequency(build)`: `{entries, players, reports}` for a table's Frequency cell.
  - `slot_label`: `ring1` → `Ring 1`.
  - `boss_anchor`: the boss card id on the trial page.
  - `build_href`: the build page filename. For a Top Builds (aggregated) build it is the build's page for one trial and boss, where its top player was found (`aggregate_builds_across_trials` copies that build's `trial_name` and `boss_name`), while the row counts every trial and boss. So on Top Builds the row's Build link names that trial and boss (two `.cell-sub` lines, and "Build, <trial>, <boss>: …" as its label, which starts with the visible words for WCAG 2.5.3), and the build name is plain text, not a link.
- **Models** (`models.py`):
  - `PlayerBuild.display_handle()`: `''` for anonymous `nil` players.
  - `CommonBuild.get_display_parts()`: (name, is_base, is_padded) tuples.
  - `CommonBuild.get_padded_subclasses()`
  - `CommonBuild.get_class_summary()`: base class, state, borrowed and assumed lines, masteries, and `missing`, the count of undetected lines.
  - `subclass_display_name()` and `normalize_class_name()`
  - `distinct_player_count(build)`: the build's different players (`identity_key` over `countable_players`), or None when the list cannot be counted. It is the player count of per-boss tables and cards when the list is whole (`_player_count` falls back to `count`; Top Builds use `unique_players`). It never raises (trial pages render without a try).
  - `share_total(build)`: the M of a "worn by N of M" share (`distinct_player_count`), or None when the share shows no counts: a list that cannot be counted, an aggregated build, or fewer than 2 different players (the one-player rule). Every share takes its M from it (the mythic share and the complete 2-piece lines), so all follow one rule.
- Mythic and complete 2-piece set detection need the imported game data (`GameData.load()`). Without it, no mythic and no 2-piece line is shown.
- None of these change `subclasses`, `build_slug` or page filenames.

### Archived Updates Are Frozen

`output/u48` to `u50` (and any other archived update) are committed HTML from their last render by `scripts/regenerate_archive.py` (u48-u50: December 2026). Template changes affect only the update the cron regenerates (`current_update`) and offline renders; archived pages keep the design of their last render until someone re-renders them on purpose (`scripts/regenerate_archive.py <prefix> --clean`, see `docs/UPDATE_FLIP.md` step 2). A re-render also prunes the archive's `static/`; the first one of an archive that still holds a full copy deletes about 1,600 tracked icons, so deploy it on its own. Never edit `output/` by hand.

### ESO-Hub Tooltips

`base.html` loads ESO-Hub's `tooltips.js`. The script attaches a hover tooltip to any `<a>` whose href matches an ESO-Hub set URL (`https://eso-hub.com/en/sets/<slug>`); it needs no class or data attribute. Set links come from the `set_link`/`mythic` macros and `eso_hub_set_url`:
```html
<a href="https://eso-hub.com/en/sets/ansuuls-torment" target="_blank" rel="noopener noreferrer">Ansuul's Torment<span class="sr-only"> (opens in new tab)</span></a>
```
Mundus links (`/en/mundus-stones/<slug>`) match none of the script's patterns, so they are plain links with no tooltip. The tooltip only appears on mouse hover.

### Responsive Design

Desktop styles are the default. The `min-width: 1024px` queries are for artwork, the build facts grid and the Top Builds Links column.
- **≥1024px**: `.art-right` heroes (trial, About) show the art as a right-hand panel, and all their children are held to the text column. Narrower screens show the art as a band above the content. Build facts sit in 4 columns.
- **769–1023px**: `th`/`td` padding drops to 8px 10px; build facts sit in 2 columns.
- **≥769px**: trial tables use `table-layout: fixed` with colgroup widths so columns line up across sections. The Links column is 7rem; on Top Builds it is `max(7rem, 144px)` from 1024px: 144px (9rem at the default text size) for the Build link's trial and boss lines, and 7rem, as on trial pages, once larger text makes 7rem the wider, so at 200% text the other columns keep their room.
- **≤768px**:
  - Tables become one card per row. The `td::before` label comes from `data-label`, so every `td` needs one.
  - Ability tiles use 3 columns (2 at ≤360px).
  - A per-boss build page's Sets fact takes the whole facts row (Top Builds build pages keep the grid).
  - Action links and buttons are 44px tall; content links are 24px or more.

## Performance Metrics

**Typical Trial Scan**:
- Duration: 5-12 minutes per trial
- Data volume: 100-500KB per trial
- Page generation: Under 1 second

**Resource Usage**:
- API points: ~200-350 per trial scan (about 5-10% of the 3,600 hourly limit)
- Storage: ~5MB per trial in builds.json
