#!/usr/bin/env python3
"""Re-render an archived update's pages from its committed builds.json.

Writes <output-root>/<prefix>/ the way main.py --regenerate-only does (the TL;DR
page, the aggregated build pages, then home, about, Build Finder, trial pages,
CSV downloads, build pages, sitemap.xml and robots.txt, social cards, then the
card prune and the static prune, which deletes the static/ files no page and
no builds.json ability_icon uses: src/eso_build_o_rama/static_prune.py), but
never the root pages (index.html, updates.html,
sitemap-index.xml, robots.txt at the output root), which CI regenerates.

It runs from any branch or worktree: it always writes production URLs
(https://esobuild.com/<prefix>/...), needs no ESO Logs credentials and never
contacts ESO Logs.

Development mode is decided as main.py decides it: from the output path
relative to the repo root (main.py writes output/<prefix> from there), so a
checkout under a directory such as ~/development is not development
mode. An output root outside the repo is checked as an absolute path.

Refuses (exit 2, nothing written or deleted) when the prefix is not in
data/update_config.json, its status is not "archived", its "ended" is not a
YYYY-MM-DD date, it is the current_update (the hourly run renders that one),
the output path would put the generator in
development mode ("dev" in it), or <output-root>/<prefix>/builds.json is
missing, unreadable or holds no readable build. Exits 1 if an error is logged
while rendering, the render writes no pages, sitemap.xml lists a page that was
not written, or a page has a canonical outside https://esobuild.com/<prefix>/
or links a CSV that was not written.

usage: regenerate_archive.py PREFIX [--clean] [--output-root DIR]

--clean deletes the top-level *.html files in <output-root>/<prefix>/ first
(regular files only; symlinks are left alone), so pages that builds.json no
longer produces disappear. builds.json, the CSVs, cards/ and everything else
stay; static/ is pruned after every render, with or without --clean
(scripts/README.md). Every committed archive's static/ already holds only what
it uses (tests/test_archives.py), so in static/ a re-render adds or changes only
files its pages and builds.json use.
"""
import argparse
import contextlib
import html
import json
import logging
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.eso_build_o_rama.data_store import CorruptedBuildsFileError, DataStore  # noqa: E402
from src.eso_build_o_rama.page_generator import PageGenerator  # noqa: E402
from src.eso_build_o_rama.static_prune import prune_update_static  # noqa: E402
from src.eso_build_o_rama.update_pages import app_version, render_update_pages  # noqa: E402

logger = logging.getLogger("regenerate_archive")

CONFIG = ROOT / "data" / "update_config.json"
SITE = "https://esobuild.com"
CANONICAL = re.compile(r'<link rel="canonical" href="([^"]*)"')
CSV_LINK = re.compile(r'href="([^"/:]+\.csv)"')
SITEMAP_LOC = re.compile(r"<loc>([^<]*)</loc>")


class Refusal(Exception):
    """A precondition failed; nothing has been written."""


def generator_path(update_dir: Path) -> Path:
    """The output path given to PageGenerator, whose development mode is "dev"
    anywhere in that path. Inside the repo it is relative to ROOT, as main.py's
    output/<prefix> is (render with ROOT as the working directory); outside the
    repo it is absolute."""
    absolute = Path(os.path.abspath(update_dir))
    for candidate in (absolute, absolute.resolve()):
        try:
            return candidate.relative_to(ROOT)
        except ValueError:
            pass
    return absolute


@contextlib.contextmanager
def working_directory(path: Path):
    old = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


class ErrorCounter(logging.Handler):
    """Counts the records at ERROR or above that reach it."""

    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.count = 0

    def emit(self, record):
        self.count += 1


def check_preconditions(prefix: str, output_root: Path) -> tuple:
    """(update directory, generator path, label) if PREFIX may be regenerated
    into output_root, else Refusal. Reads only: no file is written or deleted."""
    try:
        config = json.loads(CONFIG.read_text(encoding="utf-8"))
        updates = config.get("updates") or {}
    except (OSError, ValueError, AttributeError) as e:
        raise Refusal(f"cannot read {CONFIG}: {e}")
    matches = [(key, info) for key, info in updates.items()
               if prefix in (key, (info or {}).get("path_prefix"))]
    if not matches:
        raise Refusal(f"{prefix!r} is not an update in {CONFIG.name} (known: {', '.join(sorted(updates))})")
    key, info = matches[0]
    path_prefix = info.get("path_prefix") or key
    status = info.get("status", "")
    if status != "archived":
        raise Refusal(f"{prefix} has status {status!r}, not 'archived': only archived updates are "
                      f"regenerated with this script (the cron renders the current update)")
    if info.get("ended") is not None:
        try:
            PageGenerator.parse_end_date(info["ended"])
        except ValueError as e:
            raise Refusal(f"{prefix} in {CONFIG.name}: {e}")
    # The cron renders current_update. An archived update may still be the
    # active_update (the root redirect) during an update flip's soft launch,
    # which is exactly when its frozen pages are regenerated.
    if config.get("current_update") in (key, path_prefix):
        raise Refusal(f"{prefix} is the current_update in {CONFIG.name}; refusing to regenerate it as an archive")

    update_dir = Path(os.path.abspath(output_root / path_prefix))  # the render runs from ROOT
    gen_path = generator_path(update_dir)
    if PageGenerator.is_dev_output(gen_path):
        raise Refusal(f"{gen_path} contains 'dev', which would switch the generator to development "
                      f"mode (github.io canonicals, [DEV] titles); use another --output-root")
    builds = update_dir / "builds.json"
    try:
        if builds.is_symlink() or not builds.is_file():
            raise OSError("not a regular file")
        data = json.loads(builds.read_text(encoding="utf-8"))
        trials = data.get("trials")
        if not isinstance(trials, dict) or not trials:
            raise ValueError("no trials")
        if not any(isinstance(t, dict) and t.get("builds") for t in trials.values()):
            raise ValueError("no trial has any builds")
        if not DataStore(builds_file=str(builds)).get_all_builds():
            raise ValueError("none of its builds can be read")
    except (OSError, ValueError, AttributeError, TypeError, CorruptedBuildsFileError) as e:
        raise Refusal(f"{builds} is missing or unreadable ({e})")
    return update_dir, gen_path, info.get("label", "")


def page_files(update_dir: Path) -> list:
    """update_dir's top-level *.html regular files (symlinks left out), sorted."""
    return sorted(p for p in update_dir.glob("*.html") if p.is_file() and not p.is_symlink())


def clean_pages(update_dir: Path) -> int:
    """Delete update_dir's top-level *.html regular files (never through a
    symlink); returns how many."""
    removed = 0
    with os.scandir(update_dir) as entries:
        for entry in entries:
            if entry.name.endswith(".html") and entry.is_file(follow_symlinks=False):
                os.unlink(entry.path)
                removed += 1
    return removed


def check_render(update_dir: Path, prefix: str) -> list:
    """Problems in the rendered pages: a sitemap.xml entry with no page, a
    canonical outside SITE/<prefix>/, or a CSV link with no file."""
    problems = []
    base = f"{SITE}/{prefix}/"
    try:
        locs = [html.unescape(loc) for loc in
                SITEMAP_LOC.findall((update_dir / "sitemap.xml").read_text(encoding="utf-8"))]
    except OSError as e:
        problems.append(f"sitemap.xml: {e}")
        locs = []
    for loc in locs:
        name = loc[len(base):] if loc.startswith(base) else ""
        if not name or "/" in name:
            problems.append(f"sitemap.xml lists {loc}, which is not a page under {base}")
        elif not (update_dir / name).is_file():
            problems.append(f"sitemap.xml lists {name}, which was not written")
    for page in page_files(update_dir):
        text = page.read_text(encoding="utf-8", errors="replace")
        canonicals = [html.unescape(c) for c in CANONICAL.findall(text)]
        if canonicals != [base + page.name]:
            problems.append(f"{page.name}: canonical {canonicals}, want {base + page.name}")
        for csv_name in {html.unescape(c) for c in CSV_LINK.findall(text)}:
            if not (update_dir / csv_name).is_file():
                problems.append(f"{page.name}: links {csv_name}, which was not written")
    return problems


def regenerate(prefix: str, output_root: Path, clean: bool = False) -> int:
    try:
        update_dir, gen_path, label = check_preconditions(prefix, output_root)
    except Refusal as e:
        logger.error(f"Refusing: {e}")
        return 2
    path_prefix = update_dir.name

    started = time.time()
    errors = ErrorCounter()
    package_logger = logging.getLogger("src.eso_build_o_rama")
    package_logger.addHandler(errors)
    try:
        with working_directory(ROOT):   # gen_path may be relative to ROOT
            pg = PageGenerator(
                template_dir=str(ROOT / "templates"),
                output_dir=str(gen_path),
                update_prefix=path_prefix,
                update_label=label,
                write_cards=True,  # as the hourly run does: og:image targets must exist
            )
            if pg.is_develop or not pg.archived:  # check_preconditions guarantees neither
                logger.error(f"Generator for {gen_path}: is_develop={pg.is_develop}, "
                             f"archived={pg.archived}; nothing removed or rendered")
                return 1

            removed = clean_pages(update_dir) if clean else 0
            if clean:
                logger.info(f"--clean removed {removed} top-level .html pages from {update_dir}")

            rendered = render_update_pages(
                pg, DataStore(builds_file=str(update_dir / "builds.json")), app_version())
            pruned = pg.prune_social_cards()
            static = prune_update_static(update_dir, path_prefix) if rendered else None
            frozen = pg.frozen_at()
            ended = pg.ended
    finally:
        package_logger.removeHandler(errors)

    pages = page_files(update_dir)
    links = sorted(p.name for p in update_dir.glob("*.html") if p.is_symlink())
    written = [p for p in pages if p.stat().st_mtime >= started - 1]
    stale = [p.name for p in pages if p.stat().st_mtime < started - 1]
    csvs = sorted(p.name for p in update_dir.glob("*.csv"))
    logger.info(f"{path_prefix}: wrote {len(written)} pages, removed {removed}, "
                f"{len(pages)} pages now in {update_dir}; {len(csvs)} CSVs; "
                f"pruned {pruned} unused social cards; "
                + (f"pruned {len(static.removed)} unused static files ({static.removed_bytes / 1e6:.1f} MB); "
                   if static and not static.skipped else "static/ not pruned; ")
                + (f"update ended {ended} (last scan {frozen})" if ended else f"freeze date {frozen}"))
    if not ended:
        logger.warning(f"{prefix} has no \"ended\" in {CONFIG.name}, so its pages show the last scan "
                       f"time: set it to the day its successor launched on PC (YYYY-MM-DD) and rerun")
    if links:
        logger.warning(f"{len(links)} symlinked .html files were left alone and not checked: {links[:3]}")
    if stale:
        logger.warning(f"{len(stale)} pages were not written by this run (run with --clean to "
                       f"remove them), e.g. {stale[:3]}")

    problems = check_render(update_dir, path_prefix)
    if not rendered or not written:
        problems.insert(0, "the render wrote no pages")
    if errors.count:
        problems.insert(0, f"{errors.count} errors were logged while rendering (see above)")
    for problem in problems[:20]:
        logger.error(problem)
    if problems:
        logger.error(f"{len(problems)} problems in the rendered pages")
        return 1
    logger.info(f"All {len(pages)} canonicals are {SITE}/{path_prefix}/<file>; every sitemap page "
                f"and linked CSV exists")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("prefix", help="the archived update's path prefix, e.g. u50")
    parser.add_argument("--clean", action="store_true",
                        help="delete the update's top-level .html files before rendering")
    parser.add_argument("--output-root", default=str(ROOT / "output"),
                        help="directory holding <prefix>/ (default: the repo's output/)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    # The generator logs every page at INFO; keep its warnings and errors only.
    logging.getLogger("src.eso_build_o_rama").setLevel(logging.WARNING)
    return regenerate(args.prefix, Path(args.output_root), clean=args.clean)


if __name__ == "__main__":
    sys.exit(main())
