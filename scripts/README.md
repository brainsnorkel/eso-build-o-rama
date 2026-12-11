# Deployment Check Script

## Overview

`deployment_check.py` is a pre-deployment validation script that checks the generated HTML pages for common issues before merging to `main`.

## Requirements

```bash
pip3 install beautifulsoup4 --user
```

## Usage

```bash
# An output root: checks output-dev/<current update>/ (current_update's
# path_prefix in data/update_config.json) and, lightly, the root pages
python3 scripts/deployment_check.py output-dev

# Another update under an output root
python3 scripts/deployment_check.py output --update u50

# An update directory itself: the page checks only
python3 scripts/deployment_check.py output/u50

# The pre-merge wrapper takes the same arguments; PYTHON picks the interpreter
PYTHON=python3.14 ./scripts/pre-merge-check.sh output-dev
```

Pages live in `<output root>/<prefix>/`; the root `index.html` is only the router
to the active update. A directory is an output root when it holds
`<prefix>/index.html`. An output root without it (a router `index.html` but no
generated `<prefix>/`) is an error that lists the update directories it holds.

## Checks Performed

### Check R: Root Pages (output root only)
- ✅ Root `index.html` exists and redirects (meta refresh or `location.replace`); missing or
  no redirect is an error
- ⚠️  A redirect that is not the active update's `index.html`, or whose target is not in the
  tree, is a warning (a local tree may hold only the update just generated; CI's
  `predeploy_guard.py` is the strict check)
- ✅ `updates.html` exists (error if not); a missing link to the checked update is a warning

### Check 0: Home Page Loads
- ✅ Verifies `index.html` exists
- ✅ Checks for `<title>` tag
- ✅ Confirms trial content is present

### Check 1: Home Page Trial Content
- ✅ Each trial has build information displayed
- ✅ "Highest DPS Build" shown for each trial

### Check 2: Trial Pages Content
- ✅ Every trial whose home page tile shows a top build has its trial page (error if missing;
  tiles saying "No leaderboard data" link trials with no page and are skipped)
- ✅ Each trial page has at least 1 boss section
- ✅ Each trial page has at least 1 build listed

### Check 3: Build Pages Content
- ✅ Best player is displayed: the value of the `div.info-box` labelled "Model player" is
  neither empty nor "Unknown"
- ✅ Mundus field is present (an "Unknown" mundus, meaning none was recorded for the model player, is a warning, not a failure; Unknown on more than 80% of one trial's build pages (at least 5) fails the check, since that looks like broken mundus detection)
- ⚠️  Ability icons are present (warning if missing; slots are `div.abilities-bar > div.ability`,
  icon paths are resolved relative to the page)

### Check 4: Build Finder Page
- ✅ Filters, rows and build links are valid

### Check 5: builds.json Ability Icons
- ✅ Every `ability_icon` of every player in `<output_dir>/builds.json` has
  `<output_dir>/static/icons/<stem>.png` (error lists stem and ability name)

## Exit Codes

- **0**: All checks passed ✅
- **1**: One or more checks failed ❌

## Example Output

```
======================================================================
ESO BUILD-O-RAMA DEPLOYMENT READINESS CHECK
======================================================================
Output Directory: /path/to/output-dev

============================================================
CHECK 0: Home Page Loads
============================================================
✅ Home page loads successfully with 5 trials

============================================================
CHECK 1: Home Page Trial Content
============================================================
✅ Ossein Cage: Has build information
✅ Rockgrove: Has build information
...

======================================================================
SUMMARY
======================================================================
✅ Checks Passed: 12
❌ Checks Failed: 0

🎉 All checks passed! Ready to deploy.
======================================================================
```

## Integration with Git Workflow

### Pre-Merge Checklist

Before merging to `main`:

1. Generate builds locally:
   ```bash
   python3 -m src.eso_build_o_rama.main --trial-id 1
   ```

2. Run deployment check:
   ```bash
   python3 scripts/deployment_check.py output-dev
   ```

3. If checks pass, merge to `main`:
   ```bash
   git checkout main
   git merge develop
   git push origin main
   ```

### GitHub Actions: `predeploy_guard.py`

CI does not run `deployment_check.py` (it needs bs4 and samples pages). The workflow's
"Check the site before deploy" step runs `predeploy_guard.py` on the exact `output/`
tree it is about to upload, just before "Setup Pages" and after "Minify published
builds.json" (`publish_transforms.py`, below), so it sees what will be published:

```yaml
- name: Check the site before deploy
  run: python3 scripts/predeploy_guard.py output --current-prefix "${{ steps.update.outputs.update_prefix }}"
```

It fails (and nothing is deployed, so the live site stays as it was) when:
- `output/index.html` does not redirect to the active update's `index.html`
  (`active_update` in `data/update_config.json`), or that page is missing.
  main.py only logs a failed root-page generation, which leaves the committed
  `output/index.html` in place. (On "No reports found!", an ESO Logs outage,
  main.py rebuilds the pages from the saved `builds.json`, as it does when a scan
  finds no publishable builds; with no saved builds it writes no update pages and
  this guard stops the deploy.)
- the update the run generated has no `index.html`, `sitemap.xml` or readable
  `builds.json` with trials, or a sitemap URL has no file (a page that failed to render).
- the artifact tar of `output/` would be over 1,000,000,000 bytes, or a symlink
  in it cannot be followed (see "Published size" below). This runs in every mode.

One build page that fails to render is still listed in the sitemap, so the guard
blocks every deploy until that page is fixed. This is on purpose: the live site
keeps its last good version.

New updates: the first run of a new update (bootstrap seeds an empty `builds.json`)
deploys only if its trial has publishable builds, since the guard needs the update's
index, sitemap and at least one trial; otherwise the next run tries again.
`deploy_only` deploys the committed `output/` (each `builds.json` minified), and passes only if the
committed `output/index.html` redirects to `active_update` and that update's
`index.html` is committed. The current update's pages are built by CI and never
committed, so `deploy_only` is refused while `active_update` is the current update;
use a scan run (`gh workflow run "Generate ESO Builds (Staggered)" -f trial_id=N`).
`deploy_only` also publishes without the root `404.html` (main.py writes it on
every scan run and it is never committed), so missing pages get GitHub's default
404 until the next scan run deploys; the guard warns about it.

Pages without a social card file only produce a warning annotation. The script
uses the standard library only, so it also runs in `deploy_only` mode, where
`--current-prefix` is empty and only the root redirect, `404.html` (a warning) and
the published size are checked. Run it locally on a dev build with
`python3 scripts/predeploy_guard.py output-dev --current-prefix u51`
(the root files exist there only after a full run).

### Published size

GitHub Pages: "Published GitHub Pages sites may be no larger than 1 GB", and a
deployment times out after 10 minutes. The guard computes, to the byte, the tar
that `actions/upload-pages-artifact@v5` builds from `output/` (`tar --dereference
--hard-dereference ... --exclude=.git --exclude=.github --exclude=.[^/]* .`; the
model in `predeploy_guard.py` matched the artifact of deploy run 48637587688,
680,263,680 bytes; when `upload-pages-artifact` changes, re-check the model
against the "Archive artifact" command in a run log). Symlinks and hard links are stored as full copies, so they
save nothing (the guard warns about symlinks), and dot-names are never published.
It prints the size on every run, warns from 850,000,000 bytes and refuses the
deploy above 1,000,000,000 bytes (the strictest reading of "1 GB": GitHub does not
say whether it means 10^9 bytes or 1 GiB). A refused deploy leaves the live site
as it was, but stops hourly updates until the tree shrinks.

`tests/test_published_size.py` projects the same size for the committed `output/`
after the publish transforms, plus an allowance for the current update (the
larger of the largest committed archive and u51's size on 2026-12-11, 139.3 MB
after minify and the static prune) plus 1 MB for the root pages, and fails above
the same limit. An update flip commits a whole archive, so the freeze or flip
commit that would take the site over fails the suite (run before pushing, as
`docs/UPDATE_FLIP.md` says, and in `tests.yml`) before any deploy does; at the
warning line it reports a pytest warning.

What to do at the warning line, before the next update flip: publish less.
Every update's `static/` already holds only what its pages and `builds.json`
use (the current update's is pruned on every run, and the archives were pruned
in December 2026; see `static_prune.py` below). The archived `builds.json`
files are not fetched by any page, so dropping them needs no archive re-render.

Changes that rewrite most published files (a re-render of every archive) or
delete many can be slow to deploy. GitHub Pages can sync files slowly on the
first deploy of a new commit (later runs of the same commit take seconds): 563
of the 600 seconds deploy-pages allows (its maximum) for the u48-u50 re-render,
339 s for re-encoding the four builds.json files, 239 s for deleting 1,888 root
icons and 186 s for 1,544 u51 static files, though deleting 1,595 u50 static
files took 14 s.
Split such a change across deploys, one archive at a time.

### `publish_transforms.py`

The workflow's "Minify published builds.json" step (no `if:`, so `deploy_only`
too) runs `python3 scripts/publish_transforms.py output` after the
`builds-json-<prefix>` recovery artifact is uploaded. It rewrites every
`output/<prefix>/builds.json` as compact JSON: the same value, the same key
order, non-ASCII text written as the file wrote it (raw UTF-8 from `DataStore`),
about 53% smaller (u48-u50: 129.7 MB to 61.0 MB). Running it again changes
nothing. Each file goes through a temporary file and `os.replace`, so it is
minified or untouched; a file that is not valid UTF-8 JSON is left as it is and
the step exits 1, which stops the deploy. Committed copies stay pretty-printed
(diffs stay readable); only the published tree changes. So never run it on a
checkout's `output/`: it would rewrite the committed archives (and
`tests/test_published_size.py` fails on a committed compact `builds.json`); run
it on a copy. A `builds.json` taken from a `builds-json-<prefix>` recovery
artifact is already compact when that run's scan saved nothing (the downloaded
live file was kept); re-indent it before committing it:
`python3 -c "import json,sys; p=sys.argv[1]; d=json.load(open(p,encoding='utf-8')); json.dump(d,open(p,'w',encoding='utf-8'),indent=2,ensure_ascii=False)" builds.json`.

### `static_prune.py`

`src/eso_build_o_rama/static_prune.py` keeps an update's `static/` to the files
it publishes for a reason: every file a page of the update references (`src`,
`href`, `srcset`, CSS `url()`, `og:image`, `twitter:image`, each resolved
against the page's own URL as a browser does) plus `static/icons/<stem>.png` for
every `ability_icon` in its `builds.json` (check 5's rule, from the same walk).
Everything else under `static/` is deleted, and the directories that leaves
empty. `main.py` runs it after every render (a failure only logs a warning) and
`regenerate_archive.py` after every re-render, so the workflow has no step that
copies icons any more.

It refuses, deleting nothing and logging why, when the directory is not named
after the prefix, the output root, the update or its `static/` is a symlink (the
offline test renders link `static/` to the repo's), `static/` is missing or holds
a symlink or a non-regular file, the update holds a symlinked directory, a
directory that cannot be listed or a page that cannot be read, `builds.json` is
missing or does not parse, or there are no pages or none references `static/`. Every target must also resolve inside the real
`<output root>/<prefix>/static/`.

On its own (standard library only; never builds a `PageGenerator`, whose
`__init__` re-copies `static/`), from the repo root:

```bash
python3 -m src.eso_build_o_rama.static_prune u50            # dry run: lists u50/static/... it would delete
python3 -m src.eso_build_o_rama.static_prune u50 --apply    # deletes them
git add output/u50/static                                   # stages the deletions; never git add -A
```

Exit 0 when it ran (files a page uses but `static/` lacks are reported as a
warning; the prune never causes them), 2 when it refused. Tests:
`tests/test_static_prune.py`.

## Archived updates: `regenerate_archive.py`

Re-renders an archived update's pages (`output/<prefix>/`) from its committed
`builds.json`, the way `main.py --regenerate-only` does: the Top Builds and
aggregated build pages, home, about, Build Finder, trial pages, the CSV downloads
the pages link to, build pages, `sitemap.xml`, `robots.txt` and the social cards.
It never writes the root pages (`output/index.html`, `updates.html`,
`sitemap-index.xml`, `robots.txt`); CI regenerates those. It runs from any branch
or worktree, always writes `https://esobuild.com/<prefix>/` URLs, needs no ESO Logs
credentials and makes no network calls.

```bash
python3 scripts/regenerate_archive.py u50 --clean
python3 scripts/regenerate_archive.py u50 --clean --output-root /tmp/try   # renders /tmp/try/u50/
```

- `--clean` deletes the top-level `*.html` files in `<output-root>/<prefix>/`
  first (regular files only, symlinks are left alone), so pages that `builds.json`
  no longer produces disappear. `builds.json`, CSVs, `cards/` and anything
  else stay.
- After every render, with or without `--clean`, `static/` is pruned to the
  files the pages and `builds.json` use (`static_prune.py` above), and the
  summary line says `pruned N unused static files`. Every archive's `static/`
  already holds only what it uses, so a re-render adds or changes only files
  its pages and `builds.json` use.
- Refuses (exit 2, nothing written or deleted) if the prefix is not in
  `data/update_config.json`, its status is not `archived`, it is `current_update`
  (an archived `active_update` is fine: that is the soft launch of an update flip),
  the output path contains `dev` (development mode), or
  `<output-root>/<prefix>/builds.json` is missing, a symlink, unreadable or holds
  no readable build. Inside the repo the `dev` check looks only at the path below
  the repo root, as `main.py`'s `output/<prefix>` does, so a checkout under a
  directory such as `~/development` is fine; an `--output-root` outside the
  repo is checked whole.
- Exits 1 if an error is logged while rendering (a page that failed to render),
  the render writes no pages, `sitemap.xml` lists a page that is not there, a
  page's canonical is not `https://esobuild.com/<prefix>/<file>`, or a page links
  a CSV that was not written. Without `--clean`, pages left from an earlier run
  are kept, reported, and checked too. It logs how many pages it removed and
  wrote.
- Archived pages say "archived" in the header, and their footer and Top Builds tile
  show the update's end date (`ended` in `data/update_config.json`, e.g.
  "Update 49 ended 8 June 2026", the same calendar date in every time zone)
  instead of the render time, and its home page drops the per-trial scan times.
  An update without `ended` shows its freeze date (the latest `last_updated` in
  `builds.json`) and the per-trial scan times instead. The script logs the date
  it used, warns when `ended` is missing, and refuses an `ended` that is not a
  `YYYY-MM-DD` date.

Freezing an update at a flip: `docs/UPDATE_FLIP.md` step 2.
Tests: `python3 -m pytest tests/test_archives.py -q`

## Troubleshooting

### "No module named 'bs4'"
Install BeautifulSoup4:
```bash
pip3 install beautifulsoup4 --user
```

### "Output directory does not exist"
Generate pages first:
```bash
python3 -m src.eso_build_o_rama.main --trial-id 1
```

### False Positives

Some warnings/errors might be expected:
- **"No ability slots found"**: May occur if abilities aren't rendered in HTML
- **"No builds found" for trial pages**: May trigger on build pages misidentified as trial pages

## Customization

You can modify the script to add more checks:

1. Open `scripts/deployment_check.py`
2. Add new check methods following the pattern:
   ```python
   def check_N_description(self) -> bool:
       """Check N: Description."""
       print("\n" + "="*60)
       print("CHECK N: Description")
       print("="*60)
       
       # Your check logic here
       
       return self.checks_failed == 0
   ```
3. Add the check to `run_all_checks()` method

## Game Asset Bundle Scripts

Icons and lookup tables come from a bundle published by ESO Log Tail; see
`docs/GAME_ASSET_BUNDLE.md` for the contract and expected numbers.

### check_asset_bundle.py

Runs checks T1–T7 on a bundle zip or unzipped directory: manifest counts and SHA-1s (T1),
64×64 RGBA icons (T2), the 21 class skill lines (T3), mundus vs `api_client.py` (T4), the u49/u50
fixtures in `docs/handoff/` (T5), a live `builds.json` (T6, only with `--builds`), and an icon diff
against `static/icons` (T7, informational). Exits 1 on any contract failure; set-name and
fixture-name differences are warnings.

```bash
python3 scripts/check_asset_bundle.py /tmp/bundle/x --builds https://esobuild.com/u51/builds.json
python3 scripts/check_asset_bundle.py bundle.zip --json
```

### import_game_assets.py

Downloads a release tag with `gh` (or takes a zip/dir), runs the contract checks and refuses to
import on failure, then copies icons into `static/icons` add-or-update only (new stems and stems
whose pixels differ; pixel-identical re-encodes are skipped; nothing is deleted) and writes
`data/game/<update>/{abilities,skill_lines,mundus,sets,manifest}.json`. `*.json` is gitignored, so
stage the tables with `git add -f data/game/<update>/*.json`.

```bash
python3 scripts/import_game_assets.py esobuild-assets-u51-20261006 --dry-run
python3 scripts/import_game_assets.py /tmp/bundle/x --update u51
```

Tests: `python3 -m pytest tests/test_asset_tools.py -q`

## Support

For issues or enhancements, create a GitHub issue in the repository.
