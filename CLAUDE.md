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

### Cache Management

```bash
# View cache statistics
python -m src.eso_build_o_rama.main --cache-stats

# Clear cache before scan
python -m src.eso_build_o_rama.main --trial-id 17 --clear-cache

# Disable caching (force fresh API calls)
python -m src.eso_build_o_rama.main --trial-id 17 --no-cache

# Migrate cache to new structure
python utils/migrate_cache.py --dry-run
python utils/migrate_cache.py
```

### Testing

```bash
# Serve locally
cd output-dev && python3 -m http.server 8080

# Run deployment checks (REQUIRED before merging to main)
./scripts/pre-merge-check.sh output-dev/u51     # the update directory, not the output root
python3 scripts/deployment_check.py output-dev/u51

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

1. **Fetch Rankings**: Query ESO Logs API for top 10 ranked reports per boss
2. **Download Reports**: Fetch full report data for each ranked log
3. **Parse Player Data**: Extract gear, abilities, performance metrics
4. **Detect Subclasses**: Analyze ability usage to identify skill lines (top 3)
5. **Identify Gear Sets**: Parse equipped items to find 5-piece/2-piece sets
6. **Query Mundus Stones**: Use per-player buff queries with sourceID filtering
7. **Build Consolidation**: Group identical builds across reports, count occurrences
8. **Apply Thresholds**: Filter builds by role-based minimums (5+ DPS, 2+ tank/healer)
9. **Persist Data**: Save to `builds.json` with incremental updates
10. **Generate HTML**: Render Jinja2 templates with responsive design
11. **Deploy**: GitHub Actions pushes to GitHub Pages

### Key Architecture Patterns

**Build Identification System**:
- Build uniqueness determined by: 3 sorted subclasses + 2 sorted gear sets
- Build slug format: `subclass1-subclass2-subclass3-set1-set2`
- Normalization: lowercase, no spaces, no apostrophes
- Example: `ardent-ass-herald-deadly-strike-perfected-ansuuls-torment`

**Build Consolidation Algorithm**:
- Group all players by (trial, boss, build_slug)
- Count unique reports (not total players) for threshold checks
- Deduplicate same character appearing in multiple reports
- Select highest DPS player as representative
- Preserve mundus stone from any instance of same character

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
- `api_client.py` - ESO Logs OAuth + GraphQL client with caching and rate limiting
- `data_parser.py` - Parses API responses into PlayerBuild objects
- `build_analyzer.py` - Consolidates builds, applies thresholds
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
- `output/` tracks the frozen archives (u48-u50), the four root files and `static/icons`; the current update (u51) is built by CI and is not tracked

**Development Branch** (`develop`):
- Active development branch
- Outputs to `output-dev/` directory (gitignored)
- Does NOT trigger GitHub Actions
- Safe for local testing
- Use this for all development work

### Pre-Merge Requirements

**BEFORE merging ANY branch to main**, you MUST:

1. Generate test build: `python3 -m src.eso_build_o_rama.main --trial-id 1`
2. Run deployment check: `./scripts/pre-merge-check.sh output-dev/u51` (the update directory)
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
- The workflow has no push trigger: it runs only from the hourly cron and manual dispatch, on main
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
- `characterRankings(leaderboard: LogsOnly)` - Top-ranked players per boss
- `reportData.report` - Full report with fight data
- `reportData.report.table(dataType: Summary)` - Player performance and gear
- `reportData.report.table(dataType: Buffs, sourceID: X)` - Per-player buff uptime

**Rate Limiting Strategy**:
- API limit: 18,000 points/hour
- Report queries: 5-10 points each
- Minimum request delay: 2 seconds between calls
- Retry attempts: 3 with exponential backoff (120s, 240s, 360s)
- Typical scan: ~200 points (well under limit)
- HTTP 429 triggers automatic retry with increasing delays

### Caching System

**Cache Architecture**:
- Location: `cache/` directory (gitignored, persistent across runs)
- Structure: Subdirectories for buffs, tables, rankings, reports
- Duration: Indefinite (manual clear only)
- Effectiveness: 95-97% cache hit rate in production
- Key format: `{type}_{parameters_hash}`

**Cache Performance**:
- Reduces API calls by 97% after initial scan
- ~46MB cache with 1,500+ files (typical)
- Enables rapid rescans for testing and development
- Cache migration utilities handle structure changes

## Configuration Files

**data/update_config.json**:
- `current_update` is what the cron generates; `active_update` is where the root redirect points
- Every update carries its ESO Logs ranking `partition`; never flip without one
- Switching updates: follow `docs/UPDATE_FLIP.md` (freeze the outgoing update first)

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
- Build pages load `static/icons/` from their own update directory (refreshed every run). Pages committed before 2026-10-06 load the root copy `output/static/icons/`, which only changes when synced by hand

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
2. Download existing `builds.json` from live site
3. Create timestamped backup (keeps last 5)
4. Run scan for determined trial
5. Validate builds.json structure and content
6. Copy static icons into the update's output
7. Check the site before deploy (`scripts/predeploy_guard.py`, standard library only): fail if the root page does not redirect to the active update's index.html, or if the generated update lacks its index, sitemap, builds.json or a file for any sitemap URL. A failure leaves the live site as it was; missing social cards only warn
8. Upload artifact to GitHub Pages
9. Deploy to production

**Important**: Step 4 also draws every page's social card into the update's `cards/` (about 650 cards, ~25 s, ~50 MB). Cards are not committed for the current update; frozen archives commit theirs with the pages.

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
- `count` - Total players with this build
- `report_count` - Unique reports (used for threshold checks)
- `best_player` - Highest DPS player with this build
- `all_players` - List of all PlayerBuild instances

**Key Methods**:
- `get_display_name()` - Human-readable name with sorted subclasses
- `get_sorted_sets()` - Alphabetically sorted set list
- `meets_threshold()` - Role-based occurrence check (5+ DPS, 2+ tank/healer)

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
- Increase `min_request_delay` in APIClient initialization (default: 2.0s)
- Avoid `--clear-cache` unless absolutely necessary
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
- Archived update pages (`output/uNN/`) never pick up template changes; see "Archived Updates Are Frozen"

### Mundus Showing Unknown

Indicates player had no mundus active during fight or data parsing issue. Verify on ESO Logs directly and check application logs for buff query issues.

## Critical Implementation Notes

### DPS Preservation

DPS values MUST be preserved throughout the analysis pipeline. The build analysis process sorts players by DPS and selects the highest DPS player as the representative for each CommonBuild. Any code that modifies PlayerBuild objects must preserve the `dps` field.

### Build Consolidation Timing

Builds are NOT filtered by threshold during initial analysis. The `BuildAnalyzer` returns ALL builds from a fight, then consolidation happens across multiple reports in `DataStore`. Only after consolidation does threshold filtering occur via `get_publishable_builds()`. This allows builds to accumulate occurrences across reports before being evaluated.

### Mundus Detection Requirements

Mundus stone detection requires `sourceID` filtering in buff queries. Without per-player filtering, all mundus stones from all players appear in results. The `api_client.py` must use:
```graphql
table(dataType: Buffs, sourceID: $playerID)
```

### Branch Safety Checks

Multiple layers prevent accidental production deployment from develop:
1. The workflow runs only from the cron and manual dispatch on main (no push trigger), and only main may deploy to the github-pages environment
2. `main.py` checks git branch and exits in CI if develop detected
3. Output directory differs by branch (output/ vs output-dev/)
4. Pre-merge checks enforce validation before merging

## SEO and Social Features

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
- Frequency cells on trial pages and Top Builds (`frequency` filter, `m.frequency`) lead with entries, the tables' sort key, when a player has several ("48 entries", "32 players", "12 reports"). The Build Finder is grouped by trial (newest first), boss (Trash Builds last) and role, with metric descending within each group, and builds its own cell from the same numbers ("48 entries" over "32 players / 12 reports"). Every count of players (tables, cards, meta lines, the mythic "worn by N of M", Top Builds totals) uses `models.countable_players`: a stored list shorter than `count` is not counted, and a `count` of 0 means the list's length
- Light theme, the site's colour tokens, bundled Inter fonts (`src/eso_build_o_rama/fonts/`, SIL OFL); art from `static/social-backgrounds/` (trial pictures with the crest watermark are cut from its clear right part; the folder is not copied into the output), and for About `static/banners/about_banner.png`
- Written to `output/uNN/cards/<page>-<hash>.png` (pruning after a full run deletes only such files that no page on disk links to); the hash covers the card's content and `CARD_STYLE`, so a changed card gets a new URL (Discord and others cache by URL and ignore query strings). Bump `CARD_STYLE` when the design changes. `prune_social_cards()` deletes superseded cards after a full run
- URLs are absolute (`https://esobuild.com/uNN/cards/...`); `og:image:alt` and the build pages' descriptions are generated with the card, and use the role's own metric
- `PageGenerator(write_cards=False)` gives pages their card URLs without drawing (the test renders of whole archives use it)

### Sitemap and Robots.txt

Automatically generated on every build:
- `sitemap.xml` - All pages with last modified dates, priorities
- `robots.txt` - Allows all crawlers, points to sitemap, excludes cache/

## UI and Templates

Design system, tokens and components: `docs/visual_design.md`. Accessibility rules: `docs/accessibility.md`. Contrast ratios (with the script that computes them): `docs/color_contrast_verification.md`.

### Template Layout

- `templates/base.html` holds the design tokens and all shared CSS in one inline `<style>`. Page-only rules go in each template's `{% block page_styles %}`.
- `templates/_macros.html` holds the shared markup: `role_icon`, `breadcrumb`, `build_name`, `padded_line`, `set_list`, `mythic`, `player_cell`, `frequency` and `ext_link`. Import it with `{% import "_macros.html" as m %}`.
- `router.html` and `updates_directory.html` are standalone and carry their own copy of the tokens.

### Display Helpers

Templates use these helpers instead of formatting raw data themselves:
- **Filters** (`page_generator.py`):
  - `mythic_set(player)`: the mythic name, or None.
  - `mythic_share(build)`: `{name, worn_by, total}`. `worn_by`/`total` are None for aggregated builds, an empty player list, or one shorter than `count`; templates must not compute their own count.
  - `frequency(build)`: `{entries, players, reports}` for a table's Frequency cell.
  - `slot_label`: `ring1` → `Ring 1`.
  - `boss_anchor`: the boss card id on the trial page.
  - `build_href`: the build page filename.
- **Models** (`models.py`):
  - `PlayerBuild.display_handle()`: `''` for anonymous `nil` players.
  - `CommonBuild.get_display_parts()`: (name, is_base, is_padded) tuples.
  - `CommonBuild.get_padded_subclasses()`
  - `CommonBuild.get_class_summary()`: base class, state, borrowed and assumed lines, masteries, and `missing`, the count of undetected lines.
  - `subclass_display_name()` and `normalize_class_name()`
- Mythic detection needs the imported game data (`GameData.load()`). Without it, no mythic is shown.
- None of these change `subclasses`, `build_slug` or page filenames.

### Archived Updates Are Frozen

`output/u48` to `u50` (and any other archived update) are committed HTML from the day each update was frozen. Template changes affect only the update the cron regenerates (`current_update`) and offline renders; archived pages keep their old design until someone re-freezes them on purpose (`--regenerate-only`, see `docs/UPDATE_FLIP.md`). Never edit `output/` by hand.

### ESO-Hub Tooltips

`base.html` loads ESO-Hub's `tooltips.js`. The script attaches a hover tooltip to any `<a>` whose href matches an ESO-Hub set URL (`https://eso-hub.com/en/sets/<slug>`); it needs no class or data attribute. Set links come from the `set_link`/`mythic` macros and `eso_hub_set_url`:
```html
<a href="https://eso-hub.com/en/sets/ansuuls-torment" target="_blank" rel="noopener noreferrer">Ansuul's Torment<span class="sr-only"> (opens in new tab)</span></a>
```
Mundus links (`/en/mundus-stones/<slug>`) match none of the script's patterns, so they are plain links with no tooltip. The tooltip only appears on mouse hover.

### Responsive Design

Desktop styles are the default. The `min-width: 1024px` queries are for artwork and the build facts grid.
- **≥1024px**: `.art-right` heroes (trial, About) show the art as a right-hand panel, and all their children are held to the text column. Narrower screens show the art as a band above the content. Build facts sit in 4 columns.
- **769–1023px**: `th`/`td` padding drops to 8px 10px; build facts sit in 2 columns.
- **≥769px**: trial tables use `table-layout: fixed` with colgroup widths so columns line up across sections.
- **≤768px**:
  - Tables become one card per row. The `td::before` label comes from `data-label`, so every `td` needs one.
  - Ability tiles use 3 columns (2 at ≤360px).
  - Action links and buttons are 44px tall; content links are 24px or more.

## Performance Metrics

**Typical Trial Scan**:
- API calls: 10-15 new requests, 300+ cached
- Duration: 5-12 minutes per trial
- Data volume: 100-500KB per trial
- Page generation: Under 1 second

**Resource Usage**:
- API points: ~200 per scan (1% of 18,000 hourly limit)
- Storage: ~5MB per trial in builds.json
- Cache size: 50-200MB typical
