"""
Render one update's pages from its saved builds.json.

Shared by main.py (--regenerate-only and the no-publishable-builds fallback,
which then also write the root pages) and scripts/regenerate_archive.py (which
does not). Imports nothing that talks to ESO Logs.
"""

import logging
from pathlib import Path
from typing import Dict

from .build_analyzer import BuildAnalyzer
from .data_store import DataStore, CorruptedBuildsFileError
from .page_generator import PageGenerator

logger = logging.getLogger(__name__)


def app_version() -> str:
    """The site version from the VERSION file."""
    version_file = Path(__file__).parent.parent.parent / 'VERSION'
    try:
        return version_file.read_text().strip()
    except FileNotFoundError:
        logger.warning("VERSION file not found, using default version")
        return "1.0.0"


def render_update_pages(
    page_generator: PageGenerator, data_store: DataStore, version: str
) -> Dict[str, str]:
    """Write the update's pages (TL;DR summary, aggregated build pages, then
    generate_all_pages: home, about, Build Finder, trial pages, CSVs, build
    pages, sitemap.xml, robots.txt) from data_store's builds.json, falling back
    to its latest backup if builds.json is corrupted. No root pages and no card
    pruning: the callers do those. Returns generate_all_pages' files ({} if
    there are no builds)."""
    logger.info("Regenerating pages from existing saved builds...")
    try:
        all_saved_builds = data_store.get_all_builds()
        trials_metadata = data_store.get_trials_metadata()
    except CorruptedBuildsFileError as e:
        logger.error(f"Failed to load builds data: {e}")
        logger.info("Attempting to restore from backup...")
        try:
            backup_data = data_store.load_from_backup()
            # Reconstruct builds from backup data
            all_saved_builds = []
            for trial_name, trial_data in backup_data["trials"].items():
                builds_data = trial_data.get("builds", [])
                for build_data in builds_data:
                    build = data_store._deserialize_build(build_data)
                    if build:
                        all_saved_builds.append(build)

            trials_metadata = {}
            for trial_name, trial_data in backup_data["trials"].items():
                trials_metadata[trial_name] = {
                    "last_updated": trial_data.get("last_updated"),
                    "update_version": trial_data.get("update_version"),
                    "build_count": len(trial_data.get("builds", [])),
                }
            logger.info(f"Successfully restored {len(all_saved_builds)} builds from backup")
        except Exception as backup_error:
            logger.error(f"Backup restore also failed: {backup_error}")
            raise

    if not all_saved_builds:
        logger.warning("No existing builds found to generate pages from")
        return {}

    # Generate aggregated builds for TL;DR page and home page card
    logger.info("Generating aggregated builds for TL;DR summary...")
    aggregated_builds = BuildAnalyzer().aggregate_builds_across_trials(all_saved_builds)

    # Generate TL;DR summary page
    tldr_path = page_generator.generate_tldr_summary_page(aggregated_builds, all_saved_builds, version)
    logger.info(f"Generated TL;DR summary: {tldr_path}")

    # Generate aggregated build pages
    for role, builds in aggregated_builds.items():
        for build in builds:
            page_generator.generate_aggregated_build_page(build, "unknown", version)

    generated_files = page_generator.generate_all_pages(
        all_saved_builds,
        "unknown",
        trials_metadata,
        version,
        aggregated_builds
    )
    logger.info(f"Generated {len(generated_files)} HTML files from existing data")
    return generated_files
