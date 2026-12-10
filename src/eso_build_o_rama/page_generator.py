"""
Static Page Generator Module
Generates HTML pages for build displays.
"""

import hashlib
import logging
import json
import re
import shutil
from typing import List, Dict, Optional, Any, Tuple
from pathlib import Path
from jinja2 import Environment, FileSystemLoader, Undefined, select_autoescape
from datetime import datetime, timezone
from xml.sax.saxutils import escape as xml_escape

from .models import (
    CLASS_SKILL_LINES,
    CommonBuild,
    PlayerBuild,
    TrialReport,
    countable_players,
    distinct_player_count,
    normalize_class_name,
    share_total,
)
from .build_analyzer import BuildAnalyzer
from .csv_exporter import CSVExporter
from .game_data import GameData
from . import social_cards

logger = logging.getLogger(__name__)


class PageGenerator:
    """Generates static HTML pages for builds."""

    FINDER_ROLE_ORDER = ["dps", "healer", "tank"]

    # The update's fixed pages: their writers, breadcrumbs and sitemap entries.
    HOME_FILE = "index.html"
    ABOUT_FILE = "about.html"
    FINDER_FILE = "build-finder.html"
    TOP_BUILDS_FILE = "tldr-top-builds.html"

    def __init__(
        self,
        template_dir: str = "templates",
        output_dir: str = "output",
        update_prefix: str = "",
        update_label: str = "",
        write_cards: bool = True,
    ):
        """
        Initialize the page generator.

        Args:
            template_dir: Directory containing Jinja2 templates
            output_dir: Directory for generated HTML files
            write_cards: Write each page's social card PNG (output_dir/cards/).
                False still gives every page its card URL, but writes no file
                (for test renders of whole archives).
        """
        self.template_dir = Path(template_dir)
        self.output_dir = Path(output_dir)
        self.update_prefix = update_prefix
        self.update_label = update_label
        self.write_cards = write_cards
        self._cards_used: Dict[str, str] = {}  # page stem -> its card's file name (last write wins)
        self._all_pages_done = False        # generate_all_pages ran: safe to prune old cards
        # Project root for finding data files (independent of output_dir depth)
        self.project_root = Path(__file__).parent.parent.parent

        # Detect if this is development mode based on output directory
        self.is_develop = self.is_dev_output(output_dir)

        # An archived update (status "archived" in update_config.json) is frozen:
        # its pages say so and show its freeze date instead of the render time,
        # or the update's end date ("ended") when the config has one.
        self.archived = self.update_status(update_prefix) == "archived"
        self.ended: Optional[str] = self.end_date(update_prefix) if self.archived else None
        self._frozen_at: Optional[str] = None

        # Load boss order from trial_bosses.json
        self.boss_order = self._load_boss_order()

        # Create output directory if it doesn't exist
        self.output_dir.mkdir(parents=True, exist_ok=True)

        # Initialize CSV exporter
        self.csv_exporter = CSVExporter(output_dir=str(self.output_dir))

        # Copy static assets to output directory
        self._copy_static_assets()

        # Imported game tables (ESO-Hub paths for sets and mundus stones); None
        # when no bundle has been imported, in which case links are slugified.
        self.game_data = GameData.load(update_prefix or None)

        # Initialize Jinja2 environment
        self.env = Environment(
            loader=FileSystemLoader(str(self.template_dir)),
            autoescape=select_autoescape(["html", "xml"]),
        )

        # Add custom filters
        self.env.filters["format_dps"] = self._format_dps
        self.env.filters["format_metric"] = self._format_metric
        self.env.filters["format_percentage"] = self._format_percentage
        self.env.filters["format_timestamp"] = self._format_timestamp
        self.env.filters["eso_hub_set_url"] = self._eso_hub_set_url
        self.env.filters["eso_hub_ability_url"] = self._eso_hub_ability_url
        self.env.filters["eso_hub_mundus_url"] = self._eso_hub_mundus_url
        self.env.filters["trial_background_image"] = self._trial_background_image
        self.env.filters["trial_social_image"] = self._trial_social_image
        self.env.filters["mythic_set"] = self._mythic_set
        self.env.filters["mythic_share"] = self._mythic_share
        self.env.filters["two_piece_share"] = self._two_piece_share
        self.env.filters["frequency"] = self._frequency
        self.env.filters["slot_label"] = self._slot_label
        self.env.filters["boss_anchor"] = self._boss_anchor
        self.env.filters["build_href"] = self._build_href

        logger.info(
            f"Page generator initialized (templates: {template_dir}, output: {output_dir}, update: {update_prefix or 'none'})"
        )

    def _get_common_context(self, app_version: str = "1.0.0") -> Dict[str, Any]:
        """Get context variables common to all templates."""
        ctx = {
            "is_develop": self.is_develop,
            "app_version": app_version,
            "generated_date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        if self.update_label:
            ctx["update_label"] = self.update_label
        if self.update_prefix:
            ctx["update_prefix"] = self.update_prefix
            ctx["updates_page_url"] = "../updates.html"
        if self.archived:
            ctx["archived"] = True
            ctx["generated_date"] = self.frozen_at() or ctx["generated_date"]
            if self.ended:   # a calendar date, shown as is: no data-utc, no time zone shift
                ctx["update_ended"] = self.ended
                ctx["update_ended_text"] = self.end_date_text(self.ended)
        ctx["site_root_url"] = self._site_root() + "/"  # base.html's WebSite JSON-LD
        return ctx

    @staticmethod
    def is_dev_output(output_dir) -> bool:
        """Development mode (github.io URLs, [DEV] titles): 'dev' in the output path."""
        return "dev" in str(output_dir).lower()

    UPDATE_CONFIG = Path(__file__).parent.parent.parent / "data" / "update_config.json"

    @classmethod
    def update_info(cls, update_prefix: str) -> Dict[str, Any]:
        """The entry in data/update_config.json's "updates" whose key or
        path_prefix is update_prefix; {} if none or unreadable."""
        if not update_prefix:
            return {}
        try:
            updates = json.loads(cls.UPDATE_CONFIG.read_text(encoding="utf-8")).get("updates", {})
        except (OSError, ValueError, AttributeError) as e:
            logger.warning(f"Could not read {cls.UPDATE_CONFIG}: {e}")
            return {}
        for key, info in updates.items():
            if update_prefix in (key, info.get("path_prefix")):
                return info
        return {}

    @classmethod
    def update_status(cls, update_prefix: str) -> str:
        """The status ("active", "archived", ...) in data/update_config.json of the
        update whose key or path_prefix is update_prefix; "" if none."""
        return str(cls.update_info(update_prefix).get("status", ""))

    @staticmethod
    def parse_end_date(value: Any) -> str:
        """An update's "ended" value as a checked 'YYYY-MM-DD' string; ValueError
        if it is anything else."""
        text = str(value)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            try:
                datetime.strptime(text, "%Y-%m-%d")   # a real day of a real month
                return text
            except ValueError:
                pass
        raise ValueError(f"ended {value!r} is not a YYYY-MM-DD date")

    @classmethod
    def end_date(cls, update_prefix: str) -> Optional[str]:
        """The update's end date ('YYYY-MM-DD', the "ended" key in
        data/update_config.json: the day its successor launched); None if it has
        none or it is not a date (logged)."""
        value = cls.update_info(update_prefix).get("ended")
        if value is None:
            return None
        try:
            return cls.parse_end_date(value)
        except ValueError as e:
            logger.warning(f"Ignoring the end date of {update_prefix}: {e}")
            return None

    @staticmethod
    def end_date_text(ended: str) -> str:
        """'2026-06-08' -> '8 June 2026'. A calendar date, not an instant: the same
        for every reader whatever their time zone."""
        day = datetime.strptime(ended, "%Y-%m-%d")
        return f"{day.day} {day:%B} {day.year}"

    @staticmethod
    def latest_last_updated(trials: Dict[str, Any]) -> Optional[str]:
        """The latest trial last_updated in a builds.json 'trials' mapping, as UTC
        '%Y-%m-%dT%H:%M:%SZ' (the generated_date format the data-utc scripts read);
        None if no trial has a readable one."""
        latest = None
        for trial in (trials or {}).values():
            try:
                when = datetime.fromisoformat(str(trial.get("last_updated")))
            except (AttributeError, TypeError, ValueError):
                continue
            when = when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when.astimezone(timezone.utc)
            latest = when if latest is None or when > latest else latest
        return latest.strftime("%Y-%m-%dT%H:%M:%SZ") if latest else None

    def frozen_at(self) -> Optional[str]:
        """An archived update's freeze date: the latest last_updated in its
        output_dir/builds.json (read once); None if there is none."""
        if self._frozen_at is None:
            try:
                data = json.loads((self.output_dir / "builds.json").read_text(encoding="utf-8"))
                self._frozen_at = self.latest_last_updated(data.get("trials")) or ""
            except (OSError, ValueError, AttributeError) as e:
                logger.warning(f"No freeze date for archived {self.update_prefix}: {e}")
                self._frozen_at = ""
        return self._frozen_at or None

    def _site_root(self) -> str:
        """The site's absolute root URL, no update prefix and no trailing slash:
        the github.io project in dev, esobuild.com otherwise. Read at call time:
        tests set is_develop after construction."""
        return (
            "https://brainsnorkel.github.io/eso-build-o-rama"
            if self.is_develop
            else "https://esobuild.com"
        )

    def _base_url(self) -> str:
        """This update's absolute base URL, no trailing slash. Canonicals, og:url,
        JSON-LD breadcrumbs, sitemap.xml and robots.txt all start with it, so a
        page's canonical is its sitemap <loc>."""
        root = self._site_root()
        return f"{root}/{self.update_prefix}" if self.update_prefix else root

    def _page_url(self, filename: str) -> str:
        """Absolute URL of a page this update writes, from its file name (not
        percent-encoded, as in the sitemap)."""
        return f"{self._base_url()}/{filename}"

    def _page_context(
        self, filename: str, title: Optional[str] = None, *parents: Tuple[str, str]
    ) -> Dict[str, Any]:
        """base.html's page_url (canonical and og:url) and, given the page's title,
        its JSON-LD breadcrumbs: Home (this update's index.html), the parents as
        (name, file name with optional #anchor), then the page itself."""
        ctx: Dict[str, Any] = {"page_url": self._page_url(filename)}
        if title is not None:
            trail = (("Home", self.HOME_FILE),) + parents + ((title, filename),)
            ctx["breadcrumbs"] = [(name, self._page_url(href)) for name, href in trail]
        return ctx

    def generate_build_page(
        self, build: CommonBuild, update_version: str, app_version: str = "1.0.0"
    ) -> str:
        """
        Generate a single build page.

        Args:
            build: CommonBuild object
            update_version: Game update version (e.g., 'U48')
            app_version: Application version for display

        Returns:
            Path to generated HTML file
        """
        logger.info(f"Generating build page: {build.build_slug}")

        # Load template
        template = self.env.get_template("build_page.html")

        # Prepare data for template
        filename = self.build_page_filename(build)
        trial_page = self.trial_page_filename(build.trial_name)
        context = {
            **self._get_common_context(app_version),
            "build": build,
            "update_version": update_version,
            "best_player": build.best_player,
            "trial_href": trial_page,
            "page_title": self._get_page_title(build),
            "meta_description": self._get_meta_description(build),
            **self._safe_social(filename, lambda: self._build_social(build, filename)),
            **self._page_context(
                filename,
                build.get_display_name(),
                (build.trial_name, trial_page),
                (build.boss_name, f"{trial_page}#{self._boss_anchor(build.boss_name)}"),
            ),
        }

        # Debug: Check DPS value being passed to template
        if build.best_player:
            logger.debug(
                f"Passing to template - Best player: {build.best_player.character_name}, DPS: {build.best_player.dps:,}"
            )

        # Render template
        html = template.render(**context)

        # Generate filename with trial and boss (no version prefix)
        filepath = self.output_dir / filename

        # Write file
        filepath.write_text(html, encoding="utf-8")

        logger.info(f"Generated: {filepath}")
        return str(filepath)

    @staticmethod
    def build_page_filename(build: CommonBuild) -> str:
        """Return the build page filename (trial-boss-build_slug.html) for a build."""
        trial_slug = build.trial_name.lower().replace(" ", "-").replace("'", "")
        boss_slug = (
            build.boss_name.lower()
            .replace(" ", "-")
            .replace("'", "")
            .replace("&", "and")
            .replace("/", "-")
        )
        return f"{trial_slug}-{boss_slug}-{build.build_slug}.html"

    @staticmethod
    def trial_page_filename(trial_name: str) -> str:
        """Return the trial page filename. Unlike build pages it keeps apostrophes
        (kyne's-aegis.html): renaming would move live URLs."""
        return f"{trial_name.lower().replace(' ', '-')}.html"

    def generate_home_page(
        self,
        builds_by_trial: Dict[str, Dict[str, Dict[str, Any]]],
        trials_metadata: Optional[Dict[str, Dict[str, Any]]] = None,
        app_version: str = "1.0.0",
        aggregated_builds: Optional[Dict[str, List[CommonBuild]]] = None,
    ) -> str:
        """
        Generate the home page listing all trials.

        Args:
            builds_by_trial: Dictionary of {trial_name: {boss_name: {'builds': [builds], 'total_reports': int}}}
            trials_metadata: Optional metadata about trials including cache stats
            app_version: Application version for display
            aggregated_builds: Optional aggregated builds data for TL;DR card

        Returns:
            Path to generated HTML file
        """
        logger.info("Generating home page")

        # Load trial data to get trial IDs
        import json

        trials_file = self.project_root / "data" / "trials.json"
        with open(trials_file, "r") as f:
            trial_data = json.load(f)

        # Create a mapping of trial name to ID
        trial_id_map = {trial["name"]: trial["id"] for trial in trial_data["trials"]}

        # Prepare trial data with top build for each trial
        # Include ALL trials from trials.json, not just those with builds
        all_trial_names = set(trial_id_map.keys())
        trials_with_builds = set(builds_by_trial.keys())

        trials = []
        for trial_name in all_trial_names:
            # Get data for this trial if it exists in builds_by_trial
            all_builds = []
            if trial_name in builds_by_trial:
                bosses = builds_by_trial[trial_name]
                # Find the highest DPS build across all bosses in this trial (DPS role only)
                # Exclude trash builds - only select from actual boss fights
                for boss_name, boss_data in bosses.items():
                    # Skip trash builds
                    if boss_name == "Trash Builds":
                        continue
                    if isinstance(boss_data, dict) and "builds" in boss_data:
                        all_builds.extend(boss_data["builds"])
                    elif isinstance(boss_data, list):
                        all_builds.extend(boss_data)

            # Filter for DPS role builds only (exclude tanks and healers)
            # Also ensure we're not including any trash builds that might have slipped through
            dps_builds = [
                b
                for b in all_builds
                if b.best_player
                and b.best_player.role == "dps"
                and b.boss_name != "Trash Builds"
            ]

            if dps_builds:
                top_build = max(dps_builds, key=lambda b: b.best_player.dps)
            else:
                top_build = None

            trial_id = trial_id_map.get(trial_name, 0)  # Default to 0 if not found

            # Get last updated time from trials_metadata
            last_updated = None
            if trials_metadata and trial_name in trials_metadata:
                last_updated = trials_metadata[trial_name].get("last_updated")

            trials.append(
                {
                    "name": trial_name,
                    "href": self.trial_page_filename(trial_name),
                    "top_build": top_build,
                    "id": trial_id,
                    "last_updated": last_updated,
                    "has_data": trial_name in trials_with_builds
                    and top_build is not None
                    and len(all_builds) > 0,  # Track if trial has any data
                }
            )

        # Sort trials by trial ID in descending order (newest trials first)
        trials.sort(key=lambda t: t["id"], reverse=True)

        # Load template
        template = self.env.get_template("home.html")

        # Render template
        context = {
            **self._get_common_context(app_version),
            "trials": trials,
            **self._site_social(
                "home",
                "index",
                builds=sum(
                    len(data.get("builds", []) if isinstance(data, dict) else data)
                    for bosses in builds_by_trial.values()
                    for data in bosses.values()
                ),
                trials=sum(1 for t in trials if t["has_data"]),
            ),
            **self._page_context(self.HOME_FILE),
            "aggregated_builds": aggregated_builds,
        }
        html = template.render(**context)

        # Write file
        filepath = self.output_dir / self.HOME_FILE
        filepath.write_text(html, encoding="utf-8")

        logger.info(f"Generated home page: {filepath}")
        return str(filepath)

    def generate_router_page(self, app_version: str = "1.0.0") -> str:
        """
        Generate a root router page that redirects to the active update.

        Args:
            app_version: Application version for display

        Returns:
            Path to generated HTML file
        """
        logger.info("Generating root router page")

        config_path = self.project_root / "data" / "update_config.json"
        with open(config_path, "r", encoding="utf-8") as f:
            update_config = json.load(f)

        active_update = update_config["active_update"]
        active_update_config = update_config.get("updates", {}).get(active_update, {})
        active_prefix = active_update_config.get("path_prefix", active_update)
        redirect_url = f"{active_prefix}/index.html"
        active_update_label = active_update_config.get("label", active_update.upper())

        template = self.env.get_template("router.html")
        context = {
            **self._get_common_context(app_version),
            "redirect_url": redirect_url,
            "active_prefix": active_prefix,
            "active_update_label": active_update_label,
            **self._site_social("site", "site"),
        }
        html = template.render(**context)

        filepath = self.output_dir.parent / "index.html"
        filepath.write_text(html, encoding="utf-8")

        logger.info(f"Generated root router page: {filepath}")
        return str(filepath)

    # The 404 page (root 404.html, served by GitHub Pages for every missing path).
    # Pre-versioning root pages were copied to /u48/: a legacy root URL goes there.
    LEGACY_PREFIX = "u48"
    TRASH_BOSS = "Trash Builds"  # trial_scanner's pseudo-boss (not in trial_bosses.json)
    # A boss section on a trial page, current (<section ...><h2>) or archived (<div ...><h3>).
    BOSS_SECTION_RE = re.compile(
        r'<(?:section|div)\s+class="card(?:\s[^"]*)?"\s+id="([^"]+)">\s*<h[23][^>]*>([^<]+)</h[23]>')

    def _not_found_map(self) -> Dict[str, Any]:
        """The data 404.html's script maps a missing path with. Built from this
        generator's own file name helpers and the files under the output root:

        - bosses: [build page prefix "trial-boss-", trial page, boss anchor, trial,
          boss], longest prefix first; trials: [build page prefix "trial-", trial
          page, trial] for bosses not listed (from data/trials.json,
          data/trial_bosses.json, the Trash Builds pseudo-boss and the boss
          sections of the trial pages on disk);
        - updates: every active or archived update, with its label and which of
          its fixed and trial pages exist on disk (only those are redirect targets);
        - legacy: the build and tldr page names in output/u48/.
        """
        from types import SimpleNamespace
        from urllib.parse import urlparse

        def page_prefix(trial: str, boss: str) -> str:
            name = self.build_page_filename(SimpleNamespace(trial_name=trial, boss_name=boss, build_slug=""))
            return name[: -len(".html")]

        with open(self.project_root / "data" / "update_config.json", "r", encoding="utf-8") as f:
            config = json.load(f)
        trial_names: List[str] = []
        try:
            data_dir = Path(__file__).parent.parent.parent / "data"
            trials = json.loads((data_dir / "trials.json").read_text(encoding="utf-8")).get("trials", [])
            trial_names = [str(t["name"]) for t in trials if t.get("name")]
        except (OSError, ValueError, AttributeError, KeyError) as e:
            logger.warning(f"404 page: trials.json not read ({e}); using trial_bosses.json only")
        trial_names += [name for name in self.boss_order if name not in trial_names]

        bosses: Dict[str, List[str]] = {}
        trials_map: Dict[str, List[str]] = {}
        for trial in trial_names:
            trial_page = self.trial_page_filename(trial)
            key = page_prefix(trial, "")[:-1]  # "trial--" for an empty boss: drop one "-"
            trials_map[key] = [key, trial_page, trial]
            for boss in list(self.boss_order.get(trial, [])) + [self.TRASH_BOSS]:
                key = page_prefix(trial, boss)
                bosses[key] = [key, trial_page, self._boss_anchor(boss), trial, boss]
        trial_pages = sorted({row[1] for row in trials_map.values()})
        fixed = [self.HOME_FILE, self.FINDER_FILE, self.TOP_BUILDS_FILE, self.ABOUT_FILE]

        root = self.output_dir.parent
        updates: Dict[str, Dict[str, Any]] = {}
        for key, info in config.get("updates", {}).items():
            if str(info.get("status", "")) not in ("active", "archived"):
                continue
            prefix = str(info.get("path_prefix") or key)
            pages = [name for name in fixed + trial_pages if (root / prefix / name).is_file()]
            updates[prefix] = {"label": str(info.get("label") or prefix.upper()), "pages": pages}

        # Boss sections on the trial pages on disk: an archive can name a boss that
        # trial_bosses.json no longer lists (u48's "Arcane Knot/Xoryn").
        from html import unescape
        trial_of_page = {row[1]: row[2] for row in trials_map.values()}
        for prefix, info in updates.items():
            for name in info["pages"]:
                trial = trial_of_page.get(name)
                if trial is None:
                    continue
                text = (root / prefix / name).read_text(encoding="utf-8", errors="replace")
                for anchor, heading in self.BOSS_SECTION_RE.findall(text):
                    boss = unescape(heading).strip()
                    key = page_prefix(trial, boss)
                    if boss and key not in bosses:
                        bosses[key] = [key, name, unescape(anchor), trial, boss]

        active = config.get("active_update", "")
        active_prefix = str(config.get("updates", {}).get(active, {}).get("path_prefix") or active)
        legacy_dir = root / self.LEGACY_PREFIX
        legacy = sorted(
            p.name for p in legacy_dir.glob("*.html")
            if p.is_file() and p.name not in fixed and p.name not in trial_pages
        ) if self.LEGACY_PREFIX in updates else []

        def by_length(rows):  # longest prefix first: the script takes the first match
            return sorted(rows, key=lambda row: (-len(row[0]), row[0]))

        return {
            "base": urlparse(self._site_root()).path.rstrip("/"),
            "active": active_prefix,
            "updates": updates,
            "fixed": fixed[1:],
            "trials": by_length(trials_map.values()),
            "bosses": by_length(bosses.values()),
            "legacy": {"prefix": self.LEGACY_PREFIX, "pages": legacy},
        }

    def generate_404_page(self, app_version: str = "1.0.0") -> str:
        """Write the root 404.html (output_dir.parent: the site root on Pages).

        GitHub Pages serves it with HTTP 404 for every missing path, at that
        path, so every link and asset in it is root-relative. Its script sends a
        dead build or tldr page to the closest page that exists (the trial page's
        boss section, Top Builds, the update's home page), and a legacy root page
        to its /u48/ copy. Not in any sitemap; noindex.
        """
        logger.info("Generating root 404 page")
        nf_map = self._not_found_map()
        base, active = nf_map["base"], nf_map["active"]
        active_info = nf_map["updates"].get(active, {"label": active.upper(), "pages": []})
        context = {
            **self._get_common_context(app_version),
            "nf_map": nf_map,
            "active_label": active_info["label"],
            "home_href": f"{base}/{active}/{self.HOME_FILE}",
            "finder_href": (f"{base}/{active}/{self.FINDER_FILE}"
                            if self.FINDER_FILE in active_info["pages"] else ""),
            "updates_href": f"{base}/updates.html",
        }
        html = self.env.get_template("404.html").render(**context)

        filepath = self.output_dir.parent / "404.html"
        filepath.write_text(html, encoding="utf-8")
        logger.info(f"Generated root 404 page: {filepath}")
        return str(filepath)

    def generate_trial_page(
        self,
        trial_name: str,
        bosses: Dict[str, List[CommonBuild]],
        app_version: str = "1.0.0",
    ) -> str:
        """
        Generate a trial page with all bosses and their builds.

        Args:
            trial_name: Name of the trial
            bosses: Dictionary of {boss_name: [builds]}
            app_version: Application version for display

        Returns:
            Path to generated HTML file
        """
        logger.info(f"Generating trial page for {trial_name}")

        # Sort builds for each boss by role, then popularity (count) then DPS
        sorted_bosses = {}
        for boss_name, builds in bosses.items():
            # Define role order: DPS first, then Healer, then Tank
            role_order = {"dps": 0, "healer": 1, "tank": 2}

            sorted_builds = sorted(
                builds,
                key=lambda b: (
                    role_order.get(
                        b.best_player.role.lower() if b.best_player else "dps", 3
                    ),  # Role order (unknown roles last)
                    -b.count,  # Popularity (descending)
                    -(b.best_player.dps if b.best_player else 0),  # DPS (descending)
                ),
            )
            sorted_bosses[boss_name] = sorted_builds

        # Load template
        template = self.env.get_template("trial.html")

        # Render template
        filename = self.trial_page_filename(trial_name)
        context = {
            **self._get_common_context(app_version),
            "trial_name": trial_name,
            "bosses": sorted_bosses,
            **self._safe_social(trial_name, lambda: self._trial_social(trial_name, sorted_bosses)),
            **self._page_context(filename, trial_name),
        }
        html = template.render(**context)

        # Write file
        filepath = self.output_dir / filename
        filepath.write_text(html, encoding="utf-8")

        logger.info(f"Generated trial page: {filepath}")
        return str(filepath)

    def generate_about_page(self, app_version: str = "1.0.0") -> str:
        """
        Generate the about page.

        Args:
            app_version: Application version for display

        Returns:
            Path to generated HTML file
        """
        logger.info("Generating about page")

        # Load template
        template = self.env.get_template("about.html")

        # Render template
        context = {
            **self._get_common_context(app_version),
            **self._site_social("about", "about"),
            **self._page_context(self.ABOUT_FILE),
        }
        html = template.render(**context)

        # Write file
        filepath = self.output_dir / self.ABOUT_FILE
        filepath.write_text(html, encoding="utf-8")

        logger.info(f"Generated about page: {filepath}")
        return str(filepath)

    def _build_finder_rows(self, all_builds: List[CommonBuild]) -> List[Dict[str, Any]]:
        """
        Flatten builds into Build Finder table rows, sorted for display.

        Sort: trial id (newest first), boss order (Trash Builds last), role, metric desc.
        """
        trial_ids: Dict[str, int] = {}
        try:
            with open(
                self.project_root / "data" / "trials.json", "r", encoding="utf-8"
            ) as f:
                trial_ids = {t["name"]: t["id"] for t in json.load(f)["trials"]}
        except (FileNotFoundError, json.JSONDecodeError, KeyError) as e:
            logger.warning(f"Could not load trials.json for Build Finder sort: {e}")

        rows = []
        skipped = 0
        for build in all_builds:
            player = build.best_player
            if not player or getattr(build, "is_aggregated", False):
                continue
            class_name = normalize_class_name(player.class_name)
            role = (player.role or "").lower()
            if role not in self.FINDER_ROLE_ORDER or class_name not in CLASS_SKILL_LINES:
                skipped += 1
                continue
            report_code = player.report_code or build.report_code
            fight_id = player.fight_id or build.fight_id
            if player.player_url:
                esologs_url = player.player_url
            elif report_code:
                esologs_url = f"https://www.esologs.com/reports/{report_code}?fight={fight_id}"
            else:
                esologs_url = ""
                logger.warning(
                    f"Build Finder: no report code for {build.trial_name} / "
                    f"{build.boss_name} / {build.build_slug}; ESO Logs link will be omitted"
                )
            rows.append(
                {
                    "trial_name": build.trial_name,
                    "trial_href": self.trial_page_filename(build.trial_name),
                    "boss_name": build.boss_name,
                    "is_trash": build.boss_name == "Trash Builds",
                    "role": role,
                    "class_name": class_name,
                    "class_slug": class_name.lower(),
                    "display_parts": build.get_display_parts(abbreviated=True),
                    "sets": build.get_sorted_sets(),
                    "count": build.count,
                    "players": self._player_count(build),
                    "report_count": build.report_count,
                    "metric": player.get_primary_metric() or 0.0,
                    "metric_name": player.get_primary_metric_name(),
                    "player_name": player.player_name,
                    "character_name": player.character_name,
                    "build_url": self.build_page_filename(build),
                    "esologs_url": esologs_url,
                    "mythic_share": self._mythic_share(build),
                }
            )

        if skipped:
            logger.warning(
                f"Build Finder: skipped {skipped} build(s) with an unknown role or class"
            )

        def sort_key(row: Dict[str, Any]):
            bosses = self.boss_order.get(row["trial_name"], [])
            if not row["is_trash"] and row["boss_name"] in bosses:
                boss_index = bosses.index(row["boss_name"])
            else:
                boss_index = len(bosses) + (1 if row["is_trash"] else 0)
            role_index = (
                self.FINDER_ROLE_ORDER.index(row["role"])
                if row["role"] in self.FINDER_ROLE_ORDER
                else len(self.FINDER_ROLE_ORDER)
            )
            return (
                -trial_ids.get(row["trial_name"], 0),
                row["trial_name"],
                boss_index,
                row["boss_name"],
                role_index,
                -(row["metric"] or 0),
            )

        rows.sort(key=sort_key)
        return rows

    def generate_build_finder_page(
        self, all_builds: List[CommonBuild], app_version: str = "1.0.0"
    ) -> str:
        """
        Generate the Build Finder page (build-finder.html) listing every build
        with client-side class/role filters.

        Returns:
            Path to generated HTML file
        """
        logger.info("Generating Build Finder page")

        template = self.env.get_template("build_finder.html")
        rows = self._build_finder_rows(all_builds)
        context = {
            **self._get_common_context(app_version),
            "rows": rows,
            "class_options": [
                (name.lower(), name) for name in sorted(CLASS_SKILL_LINES.keys())
            ],
            "role_options": [("dps", "DPS"), ("healer", "Healer"), ("tank", "Tank")],
            "total_rows": len(rows),
            **self._site_social(
                "finder", "build-finder", builds=len(rows), classes=len(CLASS_SKILL_LINES),
                roles=len(self.FINDER_ROLE_ORDER),
            ),
            **self._page_context(self.FINDER_FILE, "Build Finder"),
        }
        html = template.render(**context)

        filepath = self.output_dir / self.FINDER_FILE
        filepath.write_text(html, encoding="utf-8")

        logger.info(f"Generated Build Finder page with {len(rows)} rows: {filepath}")
        return str(filepath)

    def generate_updates_page(self, app_version: str = "1.0.0") -> str:
        """
        Generate the updates directory page listing all game updates.

        Args:
            app_version: Application version for display

        Returns:
            Path to generated HTML file
        """
        logger.info("Generating updates directory page")

        update_config_file = self.project_root / "data" / "update_config.json"
        with open(update_config_file, "r") as f:
            update_config = json.load(f)

        active_update = update_config.get("active_update", "")
        updates_config = update_config.get("updates", {})

        updates: List[Dict[str, str]] = []
        for update_data in updates_config.values():
            updates.append(
                {
                    "label": str(update_data.get("label", "")),
                    "display_name": str(update_data.get("display_name", "")),
                    "path_prefix": str(update_data.get("path_prefix", "")),
                    "status": str(update_data.get("status", "pending")),
                }
            )

        labels = [u["label"] for u in updates if u["label"]]
        scope = f"from {labels[0]} to {labels[-1]}" if len(labels) > 1 else ""
        template = self.env.get_template("updates_directory.html")
        context = {
            "updates": updates,
            "active_update": active_update,
            "app_version": app_version,
            **self._site_social("updates", "updates", updates=len(updates) or None, scope=scope),
        }
        html = template.render(**context)

        filepath = self.output_dir.parent / "updates.html"
        filepath.write_text(html, encoding="utf-8")

        logger.info(f"Generated updates directory page: {filepath}")
        return str(filepath)

    def generate_tldr_summary_page(
        self,
        aggregated_builds: Dict[str, List[CommonBuild]],
        all_builds: Optional[List[CommonBuild]] = None,
        app_version: str = "1.0.0",
    ) -> str:
        """
        Generate the TL;DR summary page showing top builds across all trials.

        Args:
            aggregated_builds: Dictionary mapping role names to lists of aggregated builds
            all_builds: Optional list of all CommonBuild objects from all trials (for CSV export)
            app_version: Application version for display

        Returns:
            Path to generated HTML file
        """
        logger.info("Generating TL;DR summary page")

        # Generate combined CSV for all trials if all_builds is provided
        csv_filename = None
        if all_builds:
            try:
                csv_path = self.csv_exporter.export_all_trials_data(all_builds)
                csv_filename = "all-trials-data.csv"
                logger.info(f"✅ Generated combined CSV export: {csv_path}")
            except Exception as e:
                logger.error(f"Failed to generate combined CSV for TL;DR page: {e}")
                # Continue even if CSV generation fails

        # Create separate sections for each role
        bosses = {}

        # Define role display names and order
        role_display_names = {
            "dps": "Top DPS Builds",
            "healer": "Top Healer Builds",
            "tank": "Top Tank Builds",
        }

        role_order = {"dps": 0, "healer": 1, "tank": 2}

        # Sort roles by order and create boss sections
        for role in sorted(
            aggregated_builds.keys(), key=lambda r: role_order.get(r, 3)
        ):
            if role in aggregated_builds and aggregated_builds[role]:
                # Skip the 'trash' role - we'll handle it separately
                if role == "trash":
                    continue

                # Add boss builds section
                bosses[role_display_names[role]] = aggregated_builds[role]

        # Add consolidated trash builds section at the bottom
        if "trash" in aggregated_builds and aggregated_builds["trash"]:
            # Sort trash builds by count (most popular first)
            trash_builds = aggregated_builds["trash"]
            trash_builds.sort(key=lambda x: x.count, reverse=True)
            bosses["Top Trash Builds"] = trash_builds[:10]  # Top 10 trash builds

        # The trials the ranking draws on (Sunspire and later), oldest first
        if all_builds:
            scope_trials = BuildAnalyzer().top_builds_trials(all_builds)
        else:
            ids = BuildAnalyzer._trial_ids()
            scope_trials = sorted({t for v in bosses.values() for b in v
                                   for t in (b.trials_appeared_in or [])},
                                  key=lambda t: (ids.get(t, 0), t))
        if len(scope_trials) > 1:
            scope = f"from {scope_trials[0]} to {scope_trials[-1]}"
        elif scope_trials:
            scope = f"in {scope_trials[0]}"
        else:
            scope = ""

        # Load template
        template = self.env.get_template("trial.html")

        # Render template
        context = {
            **self._get_common_context(app_version),
            "trial_name": "Top Builds",
            "bosses": bosses,
            "top_builds_scope": scope,
            **self._site_social(
                "top_builds",
                "tldr-top-builds",
                builds=sum(len(v) for v in bosses.values()),
                trials=len(scope_trials) or None,
                scope=scope,
            ),
            **self._page_context(self.TOP_BUILDS_FILE, "Top Builds"),
            "hide_download_button": csv_filename
            is None,  # Hide only if CSV wasn't generated
            "csv_filename": csv_filename,  # Special CSV filename for TL;DR page
        }
        html = template.render(**context)

        # Write file
        filepath = self.output_dir / self.TOP_BUILDS_FILE
        filepath.write_text(html, encoding="utf-8")

        logger.info(f"Generated TL;DR summary page: {filepath}")
        return str(filepath)

    def generate_aggregated_build_page(
        self, build: CommonBuild, update_version: str, app_version: str = "1.0.0"
    ) -> str:
        """
        Generate an aggregated build page showing build data across all trials.

        Args:
            build: Aggregated CommonBuild object
            update_version: Game update version (e.g., 'U48')
            app_version: Application version for display

        Returns:
            Path to generated HTML file
        """
        logger.info(f"Generating aggregated build page: {build.build_slug}")

        # Load template
        template = self.env.get_template("build_page.html")

        # Prepare data for template
        filename = f"tldr-{build.build_slug}.html"
        context = {
            **self._get_common_context(app_version),
            "build": build,
            "update_version": update_version,
            "best_player": build.best_player,
            "trial_href": self.TOP_BUILDS_FILE,
            "page_title": self._get_page_title(build, aggregated=True),
            "meta_description": self._get_meta_description(build, aggregated=True),
            **self._safe_social(Path(filename).stem,
                                lambda: self._build_social(build, filename, aggregated=True)),
            **self._page_context(
                filename, build.get_display_name(), ("Top Builds", self.TOP_BUILDS_FILE)
            ),
            "trials_list": build.trials_appeared_in,  # Additional context for aggregated builds
            "is_aggregated": True,
        }

        # Render template
        html = template.render(**context)

        filepath = self.output_dir / filename

        # Write file
        filepath.write_text(html, encoding="utf-8")

        logger.info(f"Generated aggregated build page: {filepath}")
        return str(filepath)

    def generate_all_pages(
        self,
        all_builds: List[CommonBuild],
        update_version: str,
        trials_metadata: Optional[Dict[str, Dict[str, Any]]] = None,
        app_version: str = "1.0.0",
        aggregated_builds: Optional[Dict[str, List[CommonBuild]]] = None,
    ) -> Dict[str, str]:
        """
        Generate all build pages and index.

        Args:
            all_builds: List of all common builds
            update_version: Game update version
            trials_metadata: Optional metadata about trials including last updated times
            app_version: Application version for display
            aggregated_builds: Optional aggregated builds data for TL;DR card

        Returns:
            Dictionary mapping build slugs to file paths
        """
        logger.info(f"Generating all pages for {len(all_builds)} builds")

        generated_files = {}

        # Group builds by trial for proper site structure
        builds_by_trial = self._group_builds_by_trial(all_builds)

        # Generate home page (index.html) with trial links
        home_path = self.generate_home_page(
            builds_by_trial, trials_metadata, app_version, aggregated_builds
        )
        generated_files["home"] = home_path

        # Generate about page
        about_path = self.generate_about_page(app_version)
        generated_files["about"] = about_path

        # Generate Build Finder page (a failure must not abort the other pages)
        try:
            generated_files["build_finder"] = self.generate_build_finder_page(
                all_builds, app_version
            )
        except Exception as e:
            logger.error(f"Failed to generate Build Finder page: {e}")

        # Generate individual trial pages and CSV files
        for trial_name, trial_data in builds_by_trial.items():
            # Extract just the bosses data for trial page generation
            bosses_data = {boss: data["builds"] for boss, data in trial_data.items()}
            trial_path = self.generate_trial_page(trial_name, bosses_data, app_version)
            generated_files[f"trial_{trial_name.lower().replace(' ', '_')}"] = (
                trial_path
            )

            # Generate CSV export for this trial
            try:
                csv_path = self.csv_exporter.export_trial_data_from_builds(
                    trial_name=trial_name, builds_by_boss=bosses_data
                )
                logger.info(f"✅ Generated CSV export: {csv_path}")
            except Exception as e:
                logger.error(f"Failed to generate CSV for {trial_name}: {e}")
                # Continue even if CSV generation fails

        # Generate individual build pages
        for build in all_builds:
            try:
                filepath = self.generate_build_page(build, update_version, app_version)
                generated_files[build.build_slug] = filepath
            except Exception as e:
                logger.error(f"Error generating page for {build.build_slug}: {e}")
                continue

        # Generate sitemap.xml
        sitemap_path = self.generate_sitemap(all_builds, builds_by_trial)
        generated_files["sitemap"] = sitemap_path
        self._all_pages_done = True

        # Generate robots.txt
        robots_path = self.generate_robots_txt()
        generated_files["robots"] = robots_path

        logger.info(f"Generated {len(generated_files)} pages")
        return generated_files

    def generate_sitemap(
        self,
        all_builds: List[CommonBuild],
        builds_by_trial: Dict[str, Dict[str, Dict[str, Any]]],
    ) -> str:
        """
        Generate sitemap.xml for search engine discovery.

        Args:
            all_builds: List of all common builds
            builds_by_trial: Grouped builds by trial

        Returns:
            Path to generated sitemap.xml file
        """
        logger.info("Generating sitemap.xml")

        # Every <loc> is _page_url(filename), the same string as that page's canonical,
        # XML-escaped (& < >; apostrophes stay as they are, so today's sitemaps are unchanged).
        # Start XML document
        xml_lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
        ]

        # Current timestamp for lastmod
        lastmod = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        # An archived update's pages change only when it is regenerated
        changefreq = (lambda usual: "yearly") if self.archived else (lambda usual: usual)

        # Add home page
        xml_lines.extend(
            [
                "  <url>",
                f"    <loc>{xml_escape(self._page_url(self.HOME_FILE))}</loc>",
                f"    <lastmod>{lastmod}</lastmod>",
                f"    <changefreq>{changefreq('daily')}</changefreq>",
                "    <priority>1.0</priority>",
                "  </url>",
            ]
        )

        # Add about page
        xml_lines.extend(
            [
                "  <url>",
                f"    <loc>{xml_escape(self._page_url(self.ABOUT_FILE))}</loc>",
                f"    <lastmod>{lastmod}</lastmod>",
                f"    <changefreq>{changefreq('monthly')}</changefreq>",
                "    <priority>0.5</priority>",
                "  </url>",
            ]
        )

        # Add TL;DR summary page
        xml_lines.extend(
            [
                "  <url>",
                f"    <loc>{xml_escape(self._page_url(self.TOP_BUILDS_FILE))}</loc>",
                f"    <lastmod>{lastmod}</lastmod>",
                f"    <changefreq>{changefreq('daily')}</changefreq>",
                "    <priority>0.9</priority>",
                "  </url>",
            ]
        )

        # Add Build Finder page (only if it was actually generated)
        if (self.output_dir / self.FINDER_FILE).exists():
            xml_lines.extend(
                [
                    "  <url>",
                    f"    <loc>{xml_escape(self._page_url(self.FINDER_FILE))}</loc>",
                    f"    <lastmod>{lastmod}</lastmod>",
                    f"    <changefreq>{changefreq('daily')}</changefreq>",
                    "    <priority>0.8</priority>",
                    "  </url>",
                ]
            )

        # Add trial pages
        for trial_name in builds_by_trial.keys():
            xml_lines.extend(
                [
                    "  <url>",
                    f"    <loc>{xml_escape(self._page_url(self.trial_page_filename(trial_name)))}</loc>",
                    f"    <lastmod>{lastmod}</lastmod>",
                    f"    <changefreq>{changefreq('weekly')}</changefreq>",
                    "    <priority>0.8</priority>",
                    "  </url>",
                ]
            )

        # Add individual build pages
        for build in all_builds:
            filename = self.build_page_filename(build)

            xml_lines.extend(
                [
                    "  <url>",
                    f"    <loc>{xml_escape(self._page_url(filename))}</loc>",
                    f"    <lastmod>{lastmod}</lastmod>",
                    f"    <changefreq>{changefreq('weekly')}</changefreq>",
                    "    <priority>0.6</priority>",
                    "  </url>",
                ]
            )

        # Close XML document
        xml_lines.append("</urlset>")

        # Write sitemap
        sitemap_content = "\n".join(xml_lines)
        filepath = self.output_dir / "sitemap.xml"
        filepath.write_text(sitemap_content, encoding="utf-8")

        logger.info(
            f"Generated sitemap.xml with {xml_lines.count('  <url>')} URLs: {filepath}"
        )
        return str(filepath)

    def generate_sitemap_index(self, app_version: str = "1.0.0") -> str:
        """
        Generate sitemap index XML file referencing all update sitemaps.

        This creates the root-level sitemap-index.xml that search engines
        use to discover sitemaps for all published updates.

        Args:
            app_version: Application version for logging

        Returns:
            Path to generated sitemap-index.xml file (root directory)
        """
        logger.info("Generating sitemap-index.xml")

        # Read update config to find all active/archived updates
        config_file = self.project_root / "data" / "update_config.json"
        try:
            with open(config_file, "r") as f:
                config = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError) as e:
            logger.warning(f"Could not load update_config.json: {e}")
            config = {"updates": {}}

        # Get today's date for lastmod
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        # Build XML content
        xml_lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
        ]

        # Add sitemap entry for each active/archived update
        updates = config.get("updates", {})
        for update_key, update_data in sorted(updates.items()):
            status = update_data.get("status", "")
            # Only include active and archived updates, skip pending
            if status in ("active", "archived"):
                path_prefix = update_data.get("path_prefix", "")
                xml_lines.extend(
                    [
                        "  <sitemap>",
                        f"    <loc>https://esobuild.com/{path_prefix}/sitemap.xml</loc>",
                        f"    <lastmod>{today}</lastmod>",
                        "  </sitemap>",
                    ]
                )

        # Close XML document
        xml_lines.append("</sitemapindex>")

        # Write sitemap index to root output directory
        xml_content = "\n".join(xml_lines)
        filepath = self.output_dir.parent / "sitemap-index.xml"
        filepath.write_text(xml_content, encoding="utf-8")

        logger.info(f"Generated sitemap-index.xml: {filepath}")
        return str(filepath)

    def generate_root_robots_txt(self, app_version: str = "1.0.0") -> str:
        """
        Generate root-level robots.txt pointing to sitemap index.

        This creates the root-level robots.txt that applies to all updates
        and directs search engine crawlers to the sitemap index.

        Args:
            app_version: Application version for logging

        Returns:
            Path to generated robots.txt file (root directory)
        """
        logger.info("Generating root robots.txt")

        robots_content = """# robots.txt for ESOBuild.com
User-agent: *
Allow: /

# Sitemap index location
Sitemap: https://esobuild.com/sitemap-index.xml

# Disallow cache directory (if exposed)
Disallow: /cache/
"""

        # Write robots.txt to root output directory
        filepath = self.output_dir.parent / "robots.txt"
        filepath.write_text(robots_content, encoding="utf-8")

        logger.info(f"Generated root robots.txt: {filepath}")
        return str(filepath)

    def generate_robots_txt(self) -> str:
        """
        Generate robots.txt for search engine crawlers.

        Returns:
            Path to generated robots.txt file
        """
        logger.info("Generating robots.txt")

        robots_content = f"""# robots.txt for ESOBuild.com
User-agent: *
Allow: /

# Sitemap location
Sitemap: {self._page_url('sitemap.xml')}

# Disallow cache directory (if exposed)
Disallow: /cache/
"""

        filepath = self.output_dir / "robots.txt"
        filepath.write_text(robots_content, encoding="utf-8")

        logger.info(f"Generated robots.txt: {filepath}")
        return str(filepath)

    def _load_boss_order(self) -> Dict[str, List[str]]:
        """Load boss order from trial_bosses.json."""
        bosses_file = Path(__file__).parent.parent.parent / "data" / "trial_bosses.json"
        try:
            with open(bosses_file, "r") as f:
                data = json.load(f)
                return data.get("trial_bosses", {})
        except FileNotFoundError:
            logger.warning(f"trial_bosses.json not found at {bosses_file}")
            return {}
        except json.JSONDecodeError:
            logger.warning(f"Could not parse trial_bosses.json")
            return {}

    def _copy_static_assets(self):
        """Copy static assets to output directory."""
        static_source = Path(__file__).parent.parent.parent / "static"
        static_dest = self.output_dir / "static"

        if static_source.exists():
            # Remove existing static dir to ensure fresh copy
            if static_dest.exists():
                shutil.rmtree(static_dest)

            # Copy static directory. social-backgrounds/ (23 MB) is the source art
            # for the social cards, which are drawn from the repo's static/; no
            # page links to it, so it is not published.
            shutil.copytree(
                static_source,
                static_dest,
                ignore=shutil.ignore_patterns("social-backgrounds"),
            )
            logger.debug(f"Copied static assets to {static_dest}")
        else:
            logger.warning(f"Static assets directory not found: {static_source}")

    def _group_builds_by_trial(
        self, builds: List[CommonBuild]
    ) -> Dict[str, Dict[str, Dict[str, Any]]]:
        """Group builds by trial and boss with additional metadata, preserving boss order from trial_bosses.json."""
        grouped = {}

        # First, collect all builds
        for build in builds:
            trial = build.trial_name
            boss = build.boss_name

            if trial not in grouped:
                grouped[trial] = {}

            if boss not in grouped[trial]:
                grouped[trial][boss] = {"builds": [], "total_reports": 0}

            grouped[trial][boss]["builds"].append(build)

            # Track the highest report count for this boss (should be the same for all builds of same boss)
            if build.report_count > grouped[trial][boss]["total_reports"]:
                grouped[trial][boss]["total_reports"] = build.report_count

        # Now reorder bosses according to trial_bosses.json
        ordered_grouped = {}
        for trial, bosses_data in grouped.items():
            if trial in self.boss_order:
                # Create ordered dict based on trial_bosses.json order
                ordered_grouped[trial] = {}
                for boss_name in self.boss_order[trial]:
                    if boss_name in bosses_data:
                        ordered_grouped[trial][boss_name] = bosses_data[boss_name]

                # Add any bosses not in the order file (shouldn't happen, but just in case)
                for boss_name, data in bosses_data.items():
                    if boss_name not in ordered_grouped[trial]:
                        ordered_grouped[trial][boss_name] = data
            else:
                # Trial not in boss_order, keep original order
                ordered_grouped[trial] = bosses_data

        return ordered_grouped

    # ------------------------------------------------------------------ social cards

    CARD_DIR = "cards"
    _ROLE_WORDS = {"dps": "DPS", "healer": "Healer", "tank": "Tank"}

    def _card_base_url(self) -> str:
        # Crawlers need absolute URLs; cards are always served from esobuild.com.
        prefix = f"{self.update_prefix}/" if self.update_prefix else ""
        return f"https://esobuild.com/{prefix}{self.CARD_DIR}/"

    _SITE_CARD = {"kind": "site", "art": ["static/social-backgrounds/site_banner_characterload1200x250.png"]}

    @staticmethod
    def _art_paths(card: Dict[str, Any]) -> List[str]:
        """The card's art paths (relative to the project root), empty ones left out."""
        return [str(a) for a in (card.get("art") or []) if a]

    def _card_name(self, stem: str, card: Dict[str, Any]) -> str:
        """<page stem>-<hash>.png. The hash covers the card's content, the art
        files' sizes and social_cards.CARD_STYLE: a card whose content changes
        gets a new URL, which is what makes Discord and others fetch the new
        picture (they cache by URL and ignore query strings)."""
        art_sig = []
        for rel in self._art_paths(card):
            try:
                art_sig.append((rel, (self.project_root / rel).stat().st_size))
            except OSError:
                art_sig.append((rel, None))
        key = json.dumps([social_cards.CARD_STYLE, card, art_sig], sort_keys=True,
                         ensure_ascii=False, default=str)
        safe = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-") or "page"
        return f"{safe}-{hashlib.sha1(key.encode('utf-8')).hexdigest()[:10]}.png"

    def _draw_card(self, card: Dict[str, Any], path: Path) -> bool:
        """Draw a card to path; False (and nothing left behind) if it fails."""
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            absolute = dict(card, art=[str(self.project_root / a) for a in self._art_paths(card)])
            social_cards.render_card(absolute, str(path))
            return True
        except Exception as e:
            logger.warning(f"Social card {path.name} could not be drawn: {e!r}")
            for leftover in (path, Path(f"{path}.tmp")):
                try:
                    leftover.unlink()
                except OSError:
                    pass
            return False

    def _card_social(self, stem: str, card: Dict[str, Any], alt: str) -> Dict[str, Any]:
        """Draw a page's social card (unless it exists already): its absolute URL
        and alt text. A card that cannot be drawn is replaced by the site card,
        with the site card's alt, under the site card's own name, so the next run
        tries the page's card again; no URL (no og:image) if that fails too."""
        name = self._card_name(stem, card)
        path = self.output_dir / self.CARD_DIR / name
        if self.write_cards and not path.exists() and not self._draw_card(card, path):
            return self._site_fallback(stem)
        self._cards_used[stem] = name
        return {"social_image_url": self._card_base_url() + name, "social_image_alt": alt}

    def _site_fallback(self, stem: str) -> Dict[str, Any]:
        return {"social_image_url": self._site_card_url(stem), "social_image_alt": self._SITE_ALT["site"] + "."}

    def _site_card_url(self, stem: str) -> Optional[str]:
        name = self._card_name("site", self._SITE_CARD)
        path = self.output_dir / self.CARD_DIR / name
        if self.write_cards and not path.exists() and not self._draw_card(self._SITE_CARD, path):
            logger.error(f"No social card for {stem}: the site card could not be drawn either")
            self._cards_used.pop(stem, None)
            return None
        self._cards_used[stem] = name
        return self._card_base_url() + name

    def _safe_social(self, stem: str, make) -> Dict[str, Any]:
        """make() -> the page's social context; on any error, the site card, so
        a card problem never stops a page from being written."""
        try:
            return make()
        except Exception as e:
            logger.warning(f"Social card data for {stem} failed ({e!r}); using the site card")
            return self._site_fallback(stem)

    def prune_social_cards(self) -> int:
        """Delete card files (<stem>-<hash>.png, and leftover .tmp files) in
        output_dir/cards that no page uses: neither this run's pages nor any page
        on disk (a page left from an earlier run keeps its card). Other files are
        left alone. Only after generate_all_pages. Returns the number deleted."""
        cards = self.output_dir / self.CARD_DIR
        if not (self.write_cards and self._all_pages_done and self._cards_used and cards.is_dir()):
            return 0
        keep = set(self._cards_used.values())
        linked = re.compile(r"/" + re.escape(self.CARD_DIR) + r"/([a-z0-9-]+\.png)")
        for page in [*self.output_dir.glob("*.html"), self.output_dir.parent / "index.html",
                     self.output_dir.parent / "updates.html"]:
            try:
                keep.update(linked.findall(page.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                pass
        card_file = re.compile(r"[a-z0-9-]+-[0-9a-f]{10}\.png(\.tmp)?")   # what _card_name writes
        removed = 0
        for p in cards.iterdir():
            if p.is_file() and card_file.fullmatch(p.name) and p.name not in keep:
                p.unlink()
                removed += 1
        if removed:
            logger.info(f"Pruned {removed} superseded social cards")
        return removed

    def _role_word(self, player) -> str:
        role = str(getattr(player, "role", "") or "").strip()
        return self._ROLE_WORDS.get(role.lower(), role.capitalize() or "")

    @staticmethod
    def _class_text(build: CommonBuild) -> str:
        """'Necromancer', or 'Arcanist, subclassed with Assassination and Dawn's Wrath'."""
        cs = build.get_class_summary()
        if not cs.get("known_class"):
            return ""
        if cs.get("state") == "subclassed" and cs.get("borrowed"):
            return f"{cs['base_class']}, subclassed with {social_cards.join_and(cs['borrowed'])}"
        return str(cs["base_class"])

    @staticmethod
    def _player_count(build: CommonBuild) -> int:
        """Players as the build page's meta line counts them: different players
        (distinct_player_count, so a share's M from share_total is the same
        number) when the stored list is whole, else build.count. A Top Builds
        build counts each player once across its bosses (unique_players)."""
        if getattr(build, "is_aggregated", False) and getattr(build, "unique_players", 0):
            return int(build.unique_players)
        players = distinct_player_count(build)
        return players if players is not None else int(getattr(build, "count", 0) or 0)

    @classmethod
    def _frequency(cls, build) -> Dict[str, int]:
        """Jinja filter: a table's Frequency cell. entries is build.count, the
        key the tables sort on (one per ranked appearance; a Top Builds build
        sums its bosses); players and reports count each once. The cell leads
        with entries only when they differ from players, so the order shown
        is the order sorted."""
        return {"entries": int(getattr(build, "count", 0) or 0),
                "players": cls._player_count(build),
                "reports": int(getattr(build, "report_count", 0) or 0)}

    def _build_card(self, build: CommonBuild, aggregated: bool) -> Dict[str, Any]:
        bp = build.best_player
        metric = (bp.get_primary_metric() or 0) if bp else 0
        share = self._mythic_share(build)
        card: Dict[str, Any] = {
            "kind": "aggregated" if aggregated else "build",
            "lines": [{"name": str(n), "padded": bool(pad)} for n, _base, pad in build.get_display_parts()],
            "role": self._role_word(bp) if bp else "",
            "class_text": self._class_text(build),
            "sets": [str(x) for x in build.get_sorted_sets() if x],
            "mythic": {"name": str(share["name"]), "worn_by": share["worn_by"], "total": share["total"]}
            if share else None,
            "metric": self._format_metric(metric) if metric else "",
            "metric_unit": bp.get_primary_metric_name() if bp and metric else "",
            "player": str((bp.display_handle() or bp.character_name or "") if bp else ""),
            "players": self._player_count(build),
            "reports": int(build.report_count or 0),
            "update_label": self.update_label,
        }
        masteries = [str(m) for m in build.get_class_summary()["masteries"] if m]
        if masteries:   # only when seen, so cards without them keep their names
            card["masteries"] = masteries
        if aggregated:
            card["trials"] = [str(t) for t in (build.trials_appeared_in or [])]
            card["art"] = [self._trial_social_image("Top Builds")]
        else:
            card["where"] = f"{build.trial_name} › {build.boss_name}"
            card["art"] = [self._trial_social_image(build.trial_name)]
        return card

    def _build_social(self, build: CommonBuild, page: str, aggregated: bool = False) -> Dict[str, Any]:
        """Template context for a build page's card: URL, alt text, description."""
        card = self._build_card(build, aggregated)
        name = build.get_display_name()
        n_trials = len(card.get("trials") or [])
        where = (f"Top Builds, seen in {n_trials} trial{'s' if n_trials != 1 else ''}"
                 if aggregated else card["where"])
        who = " ".join(x for x in (card["role"], "build") if x)
        metric = f"{card['metric']} {card['metric_unit']}".strip()
        player = card["player"]
        shown = player if social_cards.renderable(player) else ""   # the card leaves out names it cannot set
        gear = ", ".join(card["sets"] + ([card["mythic"]["name"]] if card["mythic"] else []))
        alt = f"{name}: {who}, {where}"
        if card["class_text"]:
            alt += f". {card['class_text']}"
        if card.get("masteries"):
            alt += f". Masteries: {', '.join(card['masteries'])}"
        if gear:
            alt += f". Gear: {gear}"
        if metric:
            alt += f". {metric}" + (f" by {shown}" if shown else "")
        if aggregated:
            description = (f"{name} {who}, one of the Top Builds in Elder Scrolls Online: "
                           f"seen in {n_trials} trial{'s' if n_trials != 1 else ''}.")
        else:
            description = f"{name} {who} for {where} in Elder Scrolls Online."
        if metric:
            description += f" {metric}" + (f" by {player}" if player else "") + "."
        if card["sets"]:
            description += f" Sets: {', '.join(card['sets'])}."
        description += (f" {card['players']} player{'s' if card['players'] != 1 else ''} in "
                        f"{card['reports']} report{'s' if card['reports'] != 1 else ''}.")
        return {**self._card_social(Path(page).stem, card, alt + "."), "social_description": description}

    def _trial_top(self, bosses: Dict[str, List[CommonBuild]]) -> Optional[Dict[str, Any]]:
        """The DPS build that is most popular on the most bosses (trash excluded):
        per boss the most popular DPS build, grouped by name and sets."""
        boss_names = [b for b in bosses if b != "Trash Builds"]
        groups: Dict[Tuple, List] = {}
        for boss in boss_names:
            dps = [b for b in bosses[boss] if b.best_player and (b.best_player.role or "").lower() == "dps"]
            if not dps:
                continue
            lead = max(dps, key=lambda b: (b.count, b.best_player.get_primary_metric() or 0))
            groups.setdefault((lead.get_display_name(), tuple(lead.get_sorted_sets())), []).append((boss, lead))
        if not groups:
            return None
        best = max(groups.values(), key=lambda g: (len(g), sum(b.count for _, b in g)))
        lead = best[0][1]
        return {
            "role": "DPS",
            "name": lead.get_display_name(),
            "sets": [str(x) for x in lead.get_sorted_sets() if x],
            "bosses": [str(boss) for boss, _ in best],
            "every": len(best) == len(boss_names),
        }

    def _trial_social(self, trial_name: str, bosses: Dict[str, List[CommonBuild]]) -> Dict[str, Any]:
        boss_names = [str(b) for b in bosses if b != "Trash Builds"]
        builds = sum(len(v) for v in bosses.values())
        top = self._trial_top(bosses)
        card = {
            "kind": "trial",
            "trial": trial_name,
            "builds": builds,
            "bosses": boss_names,
            "trash": "Trash Builds" in bosses,
            "top": top,
            "update_label": self.update_label,
            "art": [self._trial_social_image(trial_name)],
        }
        alt = f"{trial_name}: {builds} build{'s' if builds != 1 else ''}"
        if boss_names:
            alt += f" across {len(boss_names)} boss{'es' if len(boss_names) != 1 else ''}"
            if card["trash"]:
                alt += " and trash"
        if top:
            alt += f". Most common DPS build: {top['name']} ({', '.join(top['sets'])})"
        return self._card_social(trial_name.lower().replace(" ", "-"), card, alt + ".")

    _SITE_ART = {
        "home": ["static/social-backgrounds/site_banner_characterload1200x250.png"],
        "top_builds": ["static/social-backgrounds/top-builds.png"],
        "about": ["static/banners/about_banner.png"],
        "updates": ["static/social-backgrounds/site_banner_characterload1200x250.png"],
        # A strip of the six newest trials: every trial, and unlike Top Builds.
        "finder": [f"static/social-backgrounds/{n}.png" for n in (
            "ossein_cage", "lucentcitadel", "sanitysedge", "dreadsail_reef", "rockgrove", "kynesaegis")],
    }
    _SITE_ALT = {
        "home": "Top builds for Elder Scrolls Online trials",
        "site": "ESOBuild.com: top builds for Elder Scrolls Online trials",
        "top_builds": "Top Builds: the most common builds by role",
        "finder": "Build Finder: filter every top build by class and role",
        "about": "About ESOBuild.com",
        "updates": "Updates: top trial builds for each game update",
    }

    def _site_social(self, kind: str, stem: str, scope: str = "", **counts: Optional[int]) -> Dict[str, Any]:
        def make() -> Dict[str, Any]:
            if kind == "site":       # the root pages serve whichever update is active
                card: Dict[str, Any] = dict(self._SITE_CARD)
            else:
                card = {"kind": kind, "art": self._SITE_ART[kind], "update_label": self.update_label, **counts}
            if scope:
                card["scope"] = scope
            alt = self._SITE_ALT[kind] + (f", {scope}" if scope else "")
            shown = [f"{v:,} {social_cards.COUNT_WORDS[k][v != 1]}" for k, v in counts.items()
                     if isinstance(v, int) and v > 0]
            if shown:
                alt += f" ({', '.join(shown)})"
            return self._card_social(stem, card, alt + ".")
        return self._safe_social(stem, make)

    def _get_page_title(self, build: CommonBuild, aggregated: bool = False) -> str:
        """A build page's title without the site suffix, its own on every page.

        The skill lines' short names (as the trial tables show them), the role,
        where the build was seen and its signature sets: 'Curative / Herald /
        Soldier Healer - Sanity's Edge › Spiral Descender: Perfected Pillager's
        Profit + Spell Power Cure' ('Top Builds' in place of the trial and boss
        for an aggregated build). Search results and link previews often show
        only the first 60-70 characters, so the sets come last. A page's
        filename is normally built from the same skill lines and sets within
        one trial and boss, so different page files get different titles
        (tests/test_page_titles.py checks this). build_page.html adds the
        suffix for <title> and og:title and uses the title as is for
        twitter:title. Whitespace in set names is collapsed, and blank or
        repeated names are skipped.
        """
        role = self._role_word(build.best_player) if build.best_player else ""
        head = " ".join(part for part in (build.get_display_name(abbreviated=True), role) if part)
        where = "Top Builds" if aggregated else f"{build.trial_name} › {build.boss_name}"
        stored = build.sets if isinstance(build.sets, (list, tuple)) else []
        names = {" ".join(str(name).split()) for name in stored if name}
        sets = " + ".join(sorted(name for name in names if name))
        return f"{head} - {where}: {sets}" if sets else f"{head} - {where}"

    def _get_meta_description(self, build: CommonBuild, aggregated: bool = False) -> str:
        """Meta description for a build page, with the role's own metric."""
        display_name = build.get_display_name()
        sets = " / ".join(build.sets) if build.sets else "Unknown Sets"
        bp = build.best_player
        role = self._role_word(bp) if bp else "DPS"
        metric = (bp.get_primary_metric() or 0) if bp else 0
        perf = (f"{self._format_metric(metric)} {bp.get_primary_metric_name()} with "
                if metric else "")
        reports = int(build.report_count or 0)
        seen = f"Seen in {reports} top ESO Logs report{'s' if reports != 1 else ''}."
        if aggregated:
            trials = list(build.trials_appeared_in or [])
            where = (f"one of the Top Builds in Elder Scrolls Online, seen in "
                     f"{len(trials)} trial{'s' if len(trials) != 1 else ''}"
                     + (f" ({', '.join(trials)})" if trials else ""))
            return (
                f"{display_name} {role} build, {where}. {perf}{sets} gear sets. "
                f"Complete ESO build guide with abilities, gear, and mundus stone. {seen}"
            )
        return (
            f"{display_name} {role} build for {build.trial_name} {build.boss_name} in "
            f"Elder Scrolls Online. {perf}{sets} gear sets. Complete ESO build guide "
            f"with abilities, gear, and mundus stone. {seen}"
        )

    @staticmethod
    def _format_dps(value: float) -> str:
        """Format DPS value for display."""
        if value >= 1_000_000:
            return f"{value / 1_000_000:.2f}M"
        elif value >= 1_000:
            return f"{value / 1_000:.1f}K"
        else:
            return f"{int(value)}"

    @staticmethod
    def _format_metric(value: float) -> str:
        """
        Format a metric value (DPS/HPS) for display.
        This is an alias for _format_dps to keep template code cleaner.
        """
        if value >= 1_000_000:
            return f"{value / 1_000_000:.2f}M"
        elif value >= 1_000:
            return f"{value / 1_000:.1f}K"
        else:
            return f"{int(value)}"

    @staticmethod
    def _format_percentage(value: float) -> str:
        """Format percentage value for display."""
        return f"{value:.1f}%"

    @staticmethod
    def _format_timestamp(timestamp_str: str) -> str:
        """Format timestamp for display in local time."""
        if not timestamp_str:
            return "Never"

        try:
            from datetime import datetime

            # Parse ISO format timestamp
            dt = datetime.fromisoformat(timestamp_str.replace("Z", "+00:00"))
            # Convert to local time
            local_dt = dt.astimezone()
            return local_dt.strftime("%b %d, %Y at %I:%M %p")
        except (ValueError, TypeError):
            return timestamp_str

    def _eso_hub_set_url(self, set_name: str) -> str:
        """
        ESO-Hub URL for a gear set.

        Looked up by name in the imported game data (sets.json carries the path
        ESO-Hub's sitemap lists for every set); slugified only when the set is
        unknown to the tables or no bundle is imported.

        Examples:
            "Deadly Strike" -> "https://eso-hub.com/en/sets/deadly-strike"
            "Perfected Slivers of the Null Arca" -> "https://eso-hub.com/en/sets/slivers-of-the-null-arca"
        """
        if not set_name or set_name == "N/A":
            return "#"

        if self.game_data is not None:
            url = self.game_data.set_esohub_url(set_name)
            if url:
                return url

        # Remove "Perfected" prefix
        slug = set_name.replace("Perfected ", "")

        # Convert to lowercase and slugify
        slug = slug.lower()
        slug = slug.replace("'", "")  # Remove apostrophes
        slug = slug.replace(" ", "-")  # Spaces to dashes
        slug = slug.replace("&", "and")  # Ampersand to 'and'

        return f"https://eso-hub.com/en/sets/{slug}"

    @staticmethod
    def _eso_hub_ability_url(ability_name: str) -> str:
        """
        Generate ESO-Hub URL for an ability.

        Args:
            ability_name: Name of the ability

        Returns:
            ESO-Hub URL for the ability

        Examples:
            "Crystal Weapon" -> "https://eso-hub.com/en/skills/crystal-weapon"
        """
        if not ability_name or ability_name == "Empty":
            return "#"

        # Convert to lowercase and slugify
        slug = ability_name.lower()
        slug = slug.replace("'", "")  # Remove apostrophes
        slug = slug.replace(" ", "-")  # Spaces to dashes
        slug = slug.replace("&", "and")  # Ampersand to 'and'

        return f"https://eso-hub.com/en/skills/{slug}"

    def _eso_hub_mundus_url(self, mundus_name: str) -> str:
        """
        ESO-Hub URL for a mundus stone.

        Looked up in the imported game data (mundus.json carries the sitemap
        path); otherwise built from the live pattern /en/mundus-stones/<slug>.
        (The earlier /en/guides/<slug> pattern returns 404.)

        Examples:
            "The Thief" -> "https://eso-hub.com/en/mundus-stones/the-thief"
        """
        if not mundus_name or mundus_name == "Unknown":
            return "#"

        if self.game_data is not None:
            url = self.game_data.mundus_esohub_url(mundus_name)
            if url:
                return url

        slug = mundus_name.lower()
        slug = slug.replace("'", "")  # Remove apostrophes
        slug = slug.replace(" ", "-")  # Spaces to dashes
        return f"https://eso-hub.com/en/mundus-stones/{slug}"

    # ------------------------------------------------------------ display filters
    # Every filter tolerates None / Jinja Undefined input and a missing game data
    # bundle (self.game_data is None): it returns None or '' instead of raising.

    SLOT_LABELS = {
        "ring1": "Ring 1",
        "ring2": "Ring 2",
        "main_hand": "Main hand",
        "off_hand": "Off hand",
        "backup_main_hand": "Back bar main hand",
        "backup_off_hand": "Back bar off hand",
    }

    @staticmethod
    def _is_missing(value) -> bool:
        return value is None or isinstance(value, Undefined)

    def _mythic_of(self, player) -> Optional[Tuple[str, str]]:
        """(name as stored for the player, sets.json name) of the player's mythic, or None.

        Identified by gear set_id against sets.json type "Mythic"; falls back to
        matching the player's set names against the mythic names. Never uses
        quality or piece count (some non-mythic sets are 1-piece too).
        """
        game_data = self.game_data
        if game_data is None or self._is_missing(player):
            return None
        gear = getattr(player, "gear", None) or []
        for piece in gear:
            set_id = getattr(piece, "set_id", None)
            if set_id in (None, 0, "0", ""):
                continue
            table_name = game_data.mythic_name(set_id=set_id)
            if table_name:
                return (getattr(piece, "set_name", "") or table_name, table_name)
        names = list((getattr(player, "sets_equipped", None) or {}).keys())
        names += [getattr(piece, "set_name", "") for piece in gear]
        for name in names:
            table_name = game_data.mythic_name(set_name=name)
            if table_name:
                return (name, table_name)
        return None

    def _mythic_set(self, player) -> Optional[str]:
        """Jinja filter: the player's mythic set name, or None (none worn / no game data)."""
        found = self._mythic_of(player)
        return found[0] if found else None

    def _mythic_share(self, build) -> Optional[Dict[str, Any]]:
        """Jinja filter: {name, worn_by, total} for the best player's mythic, or None.

        Counts players, not entries (a player with several entries counts once,
        as wearing it if any entry does): worn_by of total, where total is
        share_total(build), the same number _player_count gives. Both are None
        when share_total is: when there is no complete player list to count
        (an empty all_players, or one shorter than build.count), so templates
        show the mythic without a "Worn by" count rather than a total that
        disagrees with the page's; for an aggregated build; and when fewer
        than 2 different players used the build (the one-player rule), since
        "worn by 1 of 1" would only say that the model wears it.
        """
        if self._is_missing(build):
            return None
        best = getattr(build, "best_player", None)
        found = self._mythic_of(best)
        if not found:
            return None
        name, table_name = found
        total = share_total(build)
        if total is None:
            return {"name": name, "worn_by": None, "total": None}
        wearers = set()
        for player in countable_players(build):
            other = self._mythic_of(player)
            if other and other[1] == table_name:
                wearers.add(player.identity_key())
        return {"name": name, "worn_by": len(wearers), "total": total}

    def _two_piece_share(self, build) -> List[Dict[str, Any]]:
        """Jinja filter: the build page's complete 2-piece set lines, one dict
        {name, kind, worn_by, total, leader_name, leader_worn_by} per set of
        GameData.complete_two_piece_sets(best_player.gear), in its order
        (Monster, Arena, 2-piece, then name). A set already listed as a
        signature set is left out. Display only: nothing here feeds a slug,
        a page name or a threshold.

        [] for a missing build or model player, without game data, and for an
        aggregated (Top Builds) build, whose model player's pick says little
        about the aggregate's players.

        worn_by of total counts players as _mythic_share does: total is
        share_total(build) (so None for a list that cannot be counted and,
        by the one-player rule, for fewer than 2 different players; then
        worn_by and the leader are None too), and a player wears a set if any
        of their entries wears it complete. Sets are compared by set_id.

        The leader note names a rival, a set the model player's own entry
        does not wear. A rival's gate is the number of players other than
        the model (identity_key) with an entry in the model's role that wears
        it complete in the line's group (monster; a weapon set complete on
        the same bars; else the family). The rival with the highest gate
        (ties to the alphabetically first name) leads only when its gate is
        strictly greater than worn_by. leader_worn_by is the number of the
        build's players other than the model who wear it complete in any
        entry, group or role, so it is never below the gate. A player who
        wore both sets counts for each, so worn_by + leader_worn_by can
        exceed total.

        Never raises: build pages render it inside generate_build_page, and
        a raise there drops the page while the sitemap still lists it, which
        fails the pre-deploy guard. Any error is logged (ERROR, naming the
        page) and gives no lines.
        """
        try:
            if self._is_missing(build) or getattr(build, "is_aggregated", False):
                return []
            best = getattr(build, "best_player", None)
            game_data = self.game_data
            if self._is_missing(best) or game_data is None:
                return []
            model_sets = game_data.complete_two_piece_sets(getattr(best, "gear", None))
            signature = {self._set_name_key(name) for name in getattr(build, "sets", None) or []}
            lines = [s for s in model_sets if self._set_name_key(s["name"]) not in signature]
            if not lines:
                return []
            total = share_total(build)
            if total is None:
                return [self._two_piece_line(s) for s in lines]

            model_key = best.identity_key()
            model_role = str(getattr(best, "role", "") or "").lower()
            worn = {s["set_id"] for s in model_sets}   # never a rival
            wearers: Dict[str, set] = {}               # set id -> players wearing it complete
            gates: Dict[Tuple[str, Any], set] = {}     # (set id, group) -> others in the model's role
            names: Dict[str, str] = {}
            for player in countable_players(build):
                key = player.identity_key()
                gated = key != model_key and str(player.role or "").lower() == model_role
                for found in game_data.complete_two_piece_sets(player.gear):
                    set_id = found["set_id"]
                    wearers.setdefault(set_id, set()).add(key)
                    names.setdefault(set_id, found["name"])
                    if gated and set_id not in worn:
                        gates.setdefault((set_id, self._two_piece_group(found)), set()).add(key)

            result = []
            for line in lines:
                worn_by = len(wearers.get(line["set_id"], ()))
                group = self._two_piece_group(line)
                rivals = sorted(
                    ((len(keys), names[set_id], set_id) for (set_id, g), keys in gates.items() if g == group),
                    key=lambda r: (-r[0], r[1].lower(), r[2]),
                )
                if rivals and rivals[0][0] > worn_by:
                    _gate, leader, leader_id = rivals[0]
                    shown = len(wearers[leader_id] - {model_key})
                    result.append(self._two_piece_line(line, worn_by, total, leader, shown))
                else:
                    result.append(self._two_piece_line(line, worn_by, total))
            return result
        except Exception as e:  # a 2-piece line must never cost the page
            logger.error(f"Complete 2-piece sets for {self._page_for_log(build)} failed ({e!r}); "
                         f"the page lists none")
            return []

    @staticmethod
    def _set_name_key(name) -> str:
        """A set name as signature sets are compared: lowercase, no leading 'Perfected '."""
        return str(name or "").strip().lower().removeprefix("perfected ")

    @staticmethod
    def _two_piece_group(found: Dict[str, Any]):
        """The slots a complete 2-piece set fills, for the leader note: 'monster'
        (head and shoulders), ('weapon', bars) for a weapon set (complete on the
        same bars), else its family ('jewellery' or 'mixed')."""
        family = found["family"]
        if family == "weapon":
            return ("weapon", tuple(found["bars"]))
        return family

    @staticmethod
    def _two_piece_line(found: Dict[str, Any], worn_by=None, total=None,
                        leader_name=None, leader_worn_by=None) -> Dict[str, Any]:
        return {"name": found["name"], "kind": found["kind"], "worn_by": worn_by, "total": total,
                "leader_name": leader_name, "leader_worn_by": leader_worn_by}

    @classmethod
    def _page_for_log(cls, build) -> str:
        """The build page's file name for a log line, or the best stand-in."""
        try:
            return cls.build_page_filename(build)
        except Exception:
            return repr(getattr(build, "build_slug", None) or type(build).__name__)

    @classmethod
    def _slot_label(cls, slot) -> str:
        """Jinja filter: 'ring1' -> 'Ring 1', 'backup_main_hand' -> 'Back bar main hand', 'head' -> 'Head'."""
        if cls._is_missing(slot) or not slot:
            return ""
        text = str(slot).strip()
        label = cls.SLOT_LABELS.get(text.lower())
        if label:
            return label
        return text.replace("_", " ").capitalize()

    @classmethod
    def _boss_anchor(cls, boss_name) -> str:
        """Jinja filter: the boss card id, exactly as trial.html has always built it."""
        if cls._is_missing(boss_name) or not boss_name:
            return ""
        return (
            str(boss_name).lower()
            .replace(" ", "-")
            .replace("'", "")
            .replace("&", "and")
            .replace("/", "-")
            .replace(":", "")
            .replace(";", "")
        )

    @classmethod
    def _build_href(cls, build) -> str:
        """Jinja filter: relative href of a build's page (its build_page_filename)."""
        if cls._is_missing(build):
            return ""
        return cls.build_page_filename(build)

    @staticmethod
    def _trial_background_image(trial_name: str) -> str:
        """
        Get the background image path for a trial.

        Args:
            trial_name: Name of the trial (e.g., "Aetherian Archive")

        Returns:
            Path to the trial background image

        Examples:
            "Aetherian Archive" -> "static/trial-backgrounds/aetherianarchive.png"
            "Dreadsail Reef" -> "static/trial-backgrounds/dreadsail_reef.png"
        """
        # Mapping of trial names to image filenames
        trial_image_map = {
            "Aetherian Archive": "aetherianarchive",
            "Hel Ra Citadel": "helracitadel",
            "Sanctum Ophidia": "sanctum_ophidia",
            "Maw of Lorkhaj": "maw_of_lorkaj",
            "The Halls of Fabrication": "hallsoffabrication",
            "Asylum Sanctorium": "asylumsanctorium",
            "Cloudrest": "cloudrest",
            "Sunspire": "sunspire",
            "Kyne's Aegis": "kynesaegis",
            "Rockgrove": "rockgrove",
            "Dreadsail Reef": "dreadsail_reef",
            "Sanity's Edge": "sanitysedge",
            "Lucent Citadel": "lucentcitadel",
            "Ossein Cage": "ossein_cage",
            "Top Builds": "top-builds",
        }

        image_name = trial_image_map.get(trial_name, "")
        if not image_name:
            return ""

        return f"static/trial-backgrounds/{image_name}.png"

    @staticmethod
    def _trial_social_image(trial_name: str) -> str:
        """
        Get the social card background image path for a trial.

        Args:
            trial_name: Name of the trial (e.g., "Aetherian Archive")

        Returns:
            Path to the trial social background image

        Examples:
            "Aetherian Archive" -> "static/social-backgrounds/aetherianarchive.png"
            "Dreadsail Reef" -> "static/social-backgrounds/dreadsail_reef.png"
        """
        # Mapping of trial names to image filenames
        trial_image_map = {
            "Aetherian Archive": "aetherianarchive",
            "Hel Ra Citadel": "helracitadel",
            "Sanctum Ophidia": "sanctum_ophidia",
            "Maw of Lorkhaj": "maw_of_lorkaj",
            "The Halls of Fabrication": "hallsoffabrication",
            "Asylum Sanctorium": "asylumsanctorium",
            "Cloudrest": "cloudrest",
            "Sunspire": "sunspire",
            "Kyne's Aegis": "kynesaegis",
            "Rockgrove": "rockgrove",
            "Dreadsail Reef": "dreadsail_reef",
            "Sanity's Edge": "sanitysedge",
            "Lucent Citadel": "lucentcitadel",
            "Ossein Cage": "ossein_cage",
            "Top Builds": "top-builds",
        }

        image_name = trial_image_map.get(trial_name, "")
        if not image_name:
            return ""

        return f"static/social-backgrounds/{image_name}.png"
