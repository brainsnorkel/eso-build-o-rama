"""
Trial Scanner Module
Orchestrates scanning of ESO Logs trials and building analysis.
"""

import logging
import asyncio
from typing import List, Dict, Optional, Any, Set, Tuple
from datetime import datetime

from .api_client import ESOLogsAPIClient
from .data_parser import DataParser
from .build_analyzer import BuildAnalyzer
from .models import (
    TrialReport, PlayerBuild, CommonBuild, normalize_class_name, role_rank_key, select_best_player,
)

logger = logging.getLogger(__name__)

# A Class Mastery passive is an always-on buff: it counts only when it covers
# at least this share of the queried fight window (allows for a death/rez gap).
MASTERY_MIN_UPTIME = 0.90
# The game lets a character slot at most two Class Masteries.
MAX_CLASS_MASTERIES = 2
MASTERY_LINE_PREFIX = "Class Mastery ("


def class_masteries_from_buffs(
    table_data: Optional[Dict[str, Any]],
    mastery_passives: Optional[Dict[int, str]],
    fallback_window_ms: Optional[int] = None,
) -> Optional[List[str]]:
    """Class Mastery passive names from one player's source-filtered Buffs table.

    Args:
        table_data: The Buffs table ``data`` dict (``auras``, ``totalTime``) for
            the player, or None when the query did not run or failed.
        mastery_passives: Passive ability id -> name for the player's OWN class
            only, or None when there is no game data to check against.
        fallback_window_ms: Fight length to use when the table has no window.

    Returns:
        None when nothing could be checked (no table, no game data, an empty
        aura list, or no window); otherwise the names, alphabetical, of the
        own-class mastery passives up for >= MASTERY_MIN_UPTIME of the window,
        at most MAX_CLASS_MASTERIES (the highest-uptime ones). [] means checked
        and none seen; proc-only masteries never appear here.
    """
    if table_data is None or mastery_passives is None:
        return None
    auras = table_data.get('auras') or []
    if not auras:
        # A real player always has auras (mundus, CP, set bonuses); an empty
        # table means the source id matched nobody, so nothing was checked.
        return None

    window = table_data.get('totalTime') or 0
    if not window:
        start, end = table_data.get('startTime'), table_data.get('endTime')
        if start is not None and end is not None:
            window = end - start
    if not window:
        window = fallback_window_ms or 0
    if window <= 0:
        return None

    uptime_by_name: Dict[str, float] = {}
    for aura in auras:
        if not isinstance(aura, dict):
            continue
        try:
            guid = int(aura.get('guid'))
        except (TypeError, ValueError):
            continue
        if guid not in mastery_passives:
            continue
        uptime = aura.get('totalUptime') or 0
        if uptime < MASTERY_MIN_UPTIME * window:
            continue
        name = mastery_passives[guid] or aura.get('name') or ""
        if name and uptime > uptime_by_name.get(name, -1):
            uptime_by_name[name] = uptime

    ranked = sorted(uptime_by_name.items(), key=lambda item: (-item[1], item[0]))
    if len(ranked) > MAX_CLASS_MASTERIES:
        logger.warning(
            f"{len(ranked)} always-on Class Mastery passives seen "
            f"({', '.join(name for name, _ in ranked)}); keeping the "
            f"{MAX_CLASS_MASTERIES} with the highest uptime"
        )
    return sorted(name for name, _ in ranked[:MAX_CLASS_MASTERIES])


class TrialScanner:
    """Scans ESO Logs trials to identify top-performing builds."""
    
    def __init__(self, api_client: Optional[ESOLogsAPIClient] = None, update_version: Optional[str] = None):
        """
        Initialize the trial scanner.

        Args:
            api_client: Optional API client instance
            update_version: Update whose game data tables drive skill-line
                detection (data/game/<update>/); None uses the configured
                current update.
        """
        self.api_client = api_client or ESOLogsAPIClient()
        self.data_parser = DataParser()
        self.build_analyzer = BuildAnalyzer(update_version=update_version)
        # The same game data tables skill-line detection uses (None when no
        # bundle is imported; masteries then stay unchecked).
        self.game_data = getattr(self.build_analyzer.subclass_analyzer, "game_data", None)
        self._mastery_passives_by_class: Optional[Dict[str, Dict[int, str]]] = None

    def _mastery_passives(self, class_name: str) -> Optional[Dict[int, str]]:
        """Class Mastery passive id -> name for one class, from the game data bundle.

        Reads the bundle's abilities of type "passive" on the "Class Mastery
        (<Class>)" lines. Other entries on those lines (e.g. a mastery's group
        effect, which allies also carry at full uptime) never count. Malformed
        entries are skipped. Returns None when there is no game data or the
        class is not in it, so the caller records masteries as not checked
        rather than as none.
        """
        abilities = getattr(self.game_data, "abilities", None)
        if not isinstance(abilities, dict):
            return None
        if self._mastery_passives_by_class is None:
            by_class: Dict[str, Dict[int, str]] = {}
            for ability_id, entry in abilities.items():
                if not isinstance(entry, dict) or entry.get("type") != "passive":
                    continue
                line = entry.get("skill_line")
                if not isinstance(line, str) or not line.startswith(MASTERY_LINE_PREFIX):
                    continue
                owner = entry.get("class")
                if not isinstance(owner, str) or not owner.strip():
                    owner = line[len(MASTERY_LINE_PREFIX):].rstrip(")")
                name = entry.get("name")
                try:
                    by_class.setdefault(owner.strip().lower(), {})[int(ability_id)] = (
                        name if isinstance(name, str) else ""
                    )
                except (TypeError, ValueError):
                    continue
            self._mastery_passives_by_class = by_class
        return self._mastery_passives_by_class.get(normalize_class_name(class_name).lower())

    @staticmethod
    def _fight_name_matches(fight_name: Optional[str], encounter_name: Optional[str]) -> bool:
        """Return True when a fight's name denotes the given encounter.

        Fight names can be composite ("Z'Maja / Shade of Z'Maja"), so a prefix
        or suffix match around " / " also counts. encounter_name=None means no
        validation is wanted (trash fights); that case must short-circuit before
        any string concatenation, otherwise None + " /" raises TypeError and the
        fight is silently dropped (this broke every Trash Builds page in U50).
        """
        if encounter_name is None:
            return True
        fight_name = fight_name or ""
        return (fight_name == encounter_name
                or fight_name.startswith(encounter_name + " /")
                or fight_name.endswith("/ " + encounter_name))

    def _find_best_fight_for_encounter(
        self,
        report_data: Dict[str, Any],
        encounter_name: str
    ) -> Optional[Dict[str, Any]]:
        """
        Find the shortest fight for a specific encounter in a report.
        
        Args:
            report_data: Full report data
            encounter_name: Name of the encounter/boss to find
            
        Returns:
            Fight dict with the shortest duration, or None if no fights found
        """
        fights = report_data.get('fights', [])
        
        # Find all fights for this encounter (with difficulty, which indicates boss fights)
        matching_fights = []
        for fight in fights:
            fight_name = fight.get('name', '')
            difficulty = fight.get('difficulty')
            kill = fight.get('kill', False)
            
            # Match by name (exact or prefix to handle combined names like "Z'Maja / Shade of Z'Maja"),
            # has difficulty set, and is a successful kill (not a wipe)
            name_matches = self._fight_name_matches(fight_name, encounter_name)
            if name_matches and difficulty and kill:
                duration = fight.get('endTime', 0) - fight.get('startTime', 0)
                matching_fights.append({
                    'id': fight.get('id'),
                    'duration': duration,
                    'fight': fight
                })
        
        if not matching_fights:
            logger.debug(f"No successful kills found for '{encounter_name}'")
            return None
        
        # Return the shortest fight (fastest successful kill)
        shortest = min(matching_fights, key=lambda x: x['duration'])
        logger.info(f"Found {len(matching_fights)} successful kills for {encounter_name}, using fastest (fight {shortest['id']}, {shortest['duration']/1000:.1f}s)")
        return shortest['fight']
    
    async def _process_single_fight(
        self,
        report_data: Dict[str, Any],
        report_code: str,
        fight_id: int,
        trial_name: str,
        expected_encounter_name: Optional[str] = None
    ) -> Optional[TrialReport]:
        """
        Process a single fight from an already-fetched report.
        
        Args:
            report_data: Already-fetched report data
            report_code: Report code
            fight_id: Fight ID to process
            trial_name: Name of the trial
            expected_encounter_name: Expected encounter name for validation
            
        Returns:
            TrialReport or None
        """
        logger.info(f"Processing fight {fight_id} from report {report_code}")
        
        # Get fight info
        fight_info = None
        for fight in report_data.get('fights', []):
            if fight.get('id') == fight_id:
                fight_info = fight
                break
        
        if not fight_info:
            logger.error(f"Fight {fight_id} not found in report {report_code}")
            return None
        
        # Validate fight is for the expected encounter
        fight_name = fight_info.get('name', '')
        if not self._fight_name_matches(fight_name, expected_encounter_name):
            logger.warning(f"Fight {fight_id} is '{fight_name}', expected '{expected_encounter_name}' - skipping")
            return None
        
        logger.info(f"✓ Processing {fight_name} (fight {fight_id})")
        
        # Special case: Xoryn fight in Lucent Citadel
        # The fight at fight_id - 1 is the longer run-up to the Xoryn kill (ESO Logs
        # names it e.g. "Xoryn / Defense Prism / Baron Rize", without a difficulty).
        # It is published as "Defense Prism"; the scan loop uses it only for a
        # report whose own Defense Prism kill gives no players.
        override_boss_name = None
        if trial_name == "Lucent Citadel" and expected_encounter_name == "Xoryn":
            adjusted_fight_id = fight_id - 1
            logger.info(f"⚠️  Xoryn detected - adjusting fight ID from {fight_id} to {adjusted_fight_id} for Defense Prism encounter")

            # Find the adjusted fight
            adjusted_fight_info = None
            for fight in report_data.get('fights', []):
                if fight.get('id') == adjusted_fight_id:
                    adjusted_fight_info = fight
                    break

            # Only that run-up: not a wipe, nor some other fight
            if (adjusted_fight_info
                    and adjusted_fight_info.get('kill') is not False
                    and "Defense Prism" in (adjusted_fight_info.get('name') or "")):
                fight_id = adjusted_fight_id
                fight_info = adjusted_fight_info
                override_boss_name = "Defense Prism"
                logger.info(f"✓ Using adjusted fight: {adjusted_fight_info.get('name', 'Unknown')} (fight {adjusted_fight_id})")
            else:
                logger.warning(f"No Defense Prism run-up at fight {adjusted_fight_id} for Xoryn - using original fight {fight_id}")
        
        # Fetch table data with combatant info - get both Summary (for account names/roles) and DamageDone (for performance)
        summary_data = await self.api_client.get_report_table(
            report_code=report_code,
            start_time=fight_info.get('startTime'),
            end_time=fight_info.get('endTime'),
            data_type="Summary",
            include_combatant_info=True
        )
        
        damage_data = await self.api_client.get_report_table(
            report_code=report_code,
            start_time=fight_info.get('startTime'),
            end_time=fight_info.get('endTime'),
            data_type="DamageDone",
            include_combatant_info=True
        )
        
        if not damage_data:
            logger.error(f"Failed to fetch damage data for report {report_code}")
            return None
        
        # Fetch healing data for HPS calculation
        healing_data = await self.api_client.get_report_table(
            report_code=report_code,
            start_time=fight_info.get('startTime'),
            end_time=fight_info.get('endTime'),
            data_type="Healing",
            include_combatant_info=False
        )
        
        if healing_data:
            logger.info(f"✓ Fetched healing data for {report_code}")
        else:
            logger.warning(f"No healing data available for {report_code}")
        
        # Fetch casts data for CPS calculation
        casts_data = await self.api_client.get_report_table(
            report_code=report_code,
            start_time=fight_info.get('startTime'),
            end_time=fight_info.get('endTime'),
            data_type="Casts",
            include_combatant_info=False
        )
        
        if casts_data:
            logger.info(f"✓ Fetched casts data for {report_code}")
        else:
            logger.warning(f"No casts data available for {report_code}")
        
        # Parse player builds (use damage_data for performance, summary_data for account names/roles)
        players = self.data_parser.parse_report_data(
                report_data,
                damage_data,
                fight_id,
                player_details_data=summary_data,
                healing_data=healing_data,
                casts_data=casts_data
            )

        if not players:
            logger.warning(f"No players found in report {report_code}")
            return None
        
        # Filter out players with missing gear or abilities
        valid_players = [
            p for p in players 
            if (p.gear and (p.abilities_bar1 or p.abilities_bar2))
        ]
        
        logger.info(f"Found {len(valid_players)}/{len(players)} valid players")
        
        if not valid_players:
            return None

        # Each player keeps its own fight window: after consolidation a build's
        # best player can come from a different report than the build's
        # report_code, and the Buffs query must use the player's own fight.
        for player in valid_players:
            player.fight_start_time = fight_info.get('startTime')
            player.fight_end_time = fight_info.get('endTime')

        # Create trial report
        # Use the canonical encounter name when available (fight names can vary,
        # e.g. "Z'Maja / Shade of Z'Maja" vs just "Z'Maja")
        boss_name = override_boss_name if override_boss_name else (
            expected_encounter_name or fight_info.get('name', 'Unknown Boss')
        )
        trial_report = self.data_parser.create_trial_report(
            valid_players,
            trial_name,
            boss_name,
            report_code,
            update_version=self._get_update_version(report_data),
            fight_id=fight_id
        )
        
        # Analyze builds
        trial_report = self.build_analyzer.analyze_trial_report(trial_report)
        
        # Store fight context for later mundus queries (after consolidation).
        # The report keeps the window too, so role-fallback builds built from it
        # can query buffs with a valid fight window.
        trial_report.fight_start_time = fight_info.get('startTime')
        trial_report.fight_end_time = fight_info.get('endTime')
        for build in trial_report.common_builds:
            build.report_code = report_code
            build.fight_start_time = fight_info.get('startTime')
            build.fight_end_time = fight_info.get('endTime')
        
        return trial_report
    
    def _get_update_version(self, report_data: Dict[str, Any]) -> str:
        """Extract game update version from report data."""
        # Get game version from ESO Logs (e.g., "10.2.5", "10.3.0")
        game_version = report_data.get('gameVersion')
        
        if game_version:
            # ESO game versions are like "10.2.5" (major.minor.patch)
            # Extract major.minor for update number
            try:
                parts = game_version.split('.')
                if len(parts) >= 2:
                    major = int(parts[0])
                    minor = int(parts[1])
                    # ESO updates roughly: major version 10 = Update 40+
                    # Each minor version increment = 1 update
                    # Approximate mapping: 10.x.x -> U(40+x)
                    if major == 10:
                        update_num = 40 + minor
                        return f"u{update_num}"
            except (ValueError, IndexError) as e:
                logger.warning(f"Could not parse game version {game_version}: {e}")
        
        # Fallback: use date-based estimation
        start_time = report_data.get('startTime', 0)
        if start_time:
            date = datetime.fromtimestamp(start_time / 1000)
            # Return a date-based version if we can't determine the update number
            return f"unknown-{date.strftime('%Y%m%d')}"
        
        return "unknown"
    
    async def scan_all_trials(
        self,
        trial_list: List[Dict[str, Any]],
        top_n: int = 5
    ) -> Dict[str, List[TrialReport]]:
        """
        Scan all trials from a list.
        
        Args:
            trial_list: List of trial dicts with 'id', 'name', 'encounters'
            top_n: Number of top logs per trial
            
        Returns:
            Dictionary mapping trial names to their reports
        """
        logger.info(f"Scanning {len(trial_list)} trials")
        
        # Load trial_bosses.json for authoritative boss list
        from pathlib import Path
        import json
        bosses_file = Path(__file__).parent.parent.parent / "data" / "trial_bosses.json"
        with open(bosses_file, 'r') as f:
            trial_bosses_data = json.load(f)
        
        # Get zones with encounters first
        logger.info("Fetching zone and encounter data...")
        zones = await self.api_client.get_zones()
        
        all_reports = {}
        
        for trial in trial_list:
            trial_id = trial.get('id')
            trial_name = trial.get('name')
            
            if not trial_id or not trial_name:
                continue
            
            try:
                # Find this trial's zone and get its encounters
                trial_zone = None
                for zone in zones:
                    if zone['id'] == trial_id:
                        trial_zone = zone
                        break
                
                if not trial_zone or not trial_zone.get('encounters'):
                    logger.warning(f"No encounters found for {trial_name}")
                    continue
                
                encounters = trial_zone['encounters']
                logger.info(f"Found {len(encounters)} encounters for {trial_name}")
                
                if not encounters:
                    logger.warning(f"No encounters found for {trial_name}")
                    continue
                
                # Step 1: Get top reports from FINAL BOSS only (represents full trial clears)
                final_boss = encounters[-1]  # Last encounter is the final boss
                final_boss_id = final_boss['id']
                final_boss_name = final_boss['name']
                
                logger.info(f"Getting top reports from final boss: {final_boss_name} (ID: {final_boss_id})")
                top_reports_list = await self.api_client.get_top_logs(
                    zone_id=trial_id,
                    encounter_id=final_boss_id,
                    limit=top_n
                )
                
                if not top_reports_list:
                    logger.warning(f"No rankings found for final boss {final_boss_name}")
                    continue
                
                logger.info(f"Found {len(top_reports_list)} top-ranked reports from {final_boss_name}")
                
                # Step 2: For each top report, extract ALL boss fights from the trial
                trial_reports = []
                for report_data in top_reports_list:
                    report_code = report_data.get('code')
                    
                    if not report_code:
                        continue
                    
                    try:
                        # Fetch full report once
                        full_report = await self.api_client.get_report(report_code)
                        if not full_report:
                            logger.error(f"Failed to fetch report {report_code}")
                            continue
                        
                        logger.info(f"Processing report {report_code} for all bosses")
                        
                        # Track which bosses we've processed, and the fights published
                        # for them (trash must not count those players again)
                        processed_bosses = set()
                        boss_fight_ids = set()

                        # Step 2a/2b: Process each boss: the API encounters, then bosses
                        # trial_bosses.json lists that the API does not (intermediate bosses
                        # like Spiral Descender). A report gives each boss at most one fight.
                        api_bosses = [encounter['name'] for encounter in encounters]
                        listed_bosses = trial_bosses_data.get('trial_bosses', {}).get(trial_name, [])
                        extra_bosses = [boss for boss in listed_bosses if boss not in api_bosses]
                        if extra_bosses:
                            logger.info(f"Scanning for {len(extra_bosses)} additional boss(es) not in API encounters: {extra_bosses}")

                        # Lucent Citadel's Xoryn kill is published as Defense Prism, from
                        # the fight before it (see _process_single_fight). It goes last and
                        # only stands in for a report whose own Defense Prism kill gives nothing.
                        published_as = {"Xoryn": "Defense Prism"} if trial_name == "Lucent Citadel" else {}
                        boss_names = sorted(api_bosses + extra_bosses, key=lambda boss: boss in published_as)

                        for boss_name in boss_names:
                            if published_as.get(boss_name, boss_name) in processed_bosses:
                                continue

                            # Find the shortest/fastest kill for this boss in the report
                            best_fight = self._find_best_fight_for_encounter(
                                full_report,
                                boss_name
                            )

                            if not best_fight:
                                logger.debug(f"No fights found for {boss_name} in report {report_code}")
                                continue

                            # Process this boss fight
                            try:
                                trial_report = await self._process_single_fight(
                                    full_report,
                                    report_code,
                                    best_fight['id'],
                                    trial_name,
                                    boss_name
                                )
                                if trial_report:
                                    trial_reports.append(trial_report)
                                    # Also the name it was published under
                                    processed_bosses.update((boss_name, trial_report.boss_name))
                                    # The fight actually used: for Xoryn, the run-up
                                    boss_fight_ids.add(trial_report.fight_id)
                                    if boss_name in extra_bosses:
                                        logger.info(f"✓ Processed additional boss: {boss_name}")
                            except Exception as e:
                                logger.error(f"Error processing {boss_name} (fight {best_fight['id']}) in report {report_code}: {e}")
                                continue

                        # Step 2c: Process trash fights from this report
                        logger.info(f"Processing trash fights from report {report_code}")
                        trash_fights = self._get_trash_fights(full_report, trial_name, boss_fight_ids)
                        
                        if trash_fights:
                            logger.info(f"Found {len(trash_fights)} trash fights in report {report_code}")
                            
                            # Select representative trash fights (median and longest)
                            selected_trash_fights = self._select_representative_trash_fights(trash_fights)
                            
                            # Process each selected trash fight with boss_name="Trash Builds"
                            for trash_fight in selected_trash_fights:
                                try:
                                    # Process this trash fight (skip name validation)
                                    trial_report = await self._process_single_fight(
                                        full_report,
                                        report_code,
                                        trash_fight['id'],
                                        trial_name,
                                        None  # Skip name validation for trash fights
                                    )
                                    if trial_report:
                                        # Override boss name to consolidate all trash
                                        trial_report.boss_name = "Trash Builds"
                                        # Also update boss names of individual builds
                                        for build in trial_report.common_builds:
                                            build.boss_name = "Trash Builds"
                                        trial_reports.append(trial_report)
                                        logger.info(f"✓ Processed trash fight: Trash Builds (duration: {trash_fight['duration']/1000:.1f}s)")
                                except Exception as e:
                                    logger.error(f"Error processing trash fight {trash_fight['id']} in report {report_code}: {e}")
                                    continue
                        else:
                            logger.info(f"No trash fights found in report {report_code}")
                                
                    except Exception as e:
                        logger.error(f"Error processing report {report_code}: {e}")
                        continue
                
                if trial_reports:
                    all_reports[trial_name] = trial_reports
                    
            except (KeyError, ValueError, TypeError) as e:
                logger.error(f"Error scanning {trial_name}: {e}")
                continue
            except Exception as e:
                logger.error(f"Unexpected error scanning {trial_name}: {e}")
                continue
        
        logger.info(f"Completed scanning {len(all_reports)} trials")
        return all_reports
    
    @staticmethod
    def _character_key(player: PlayerBuild) -> Tuple[str, str]:
        """Identity under which buff results may be shared: character name within one report.

        A report is one raid on one megaserver, so a character name names one
        character there, and their mundus and masteries do not change between
        its fights. Across reports the same name can be another server's
        character, or the same character with a different mundus on another
        night, so results are never shared across reports.
        """
        return (player.report_code or "", player.character_name or "")

    @staticmethod
    def _apply_buff_result(player: PlayerBuild, mundus: Optional[str], masteries: Optional[List[str]]) -> None:
        """Fill a player's missing mundus and masteries; never overwrite found values."""
        if mundus and not player.mundus:
            player.mundus = mundus
        if masteries is not None and not player.class_masteries:
            player.class_masteries = list(masteries)

    @staticmethod
    def _buff_query_target(build: CommonBuild) -> Optional[Tuple[str, int, Optional[int], Optional[int]]]:
        """(report_code, fight_id, start_ms, end_ms) of the best player's OWN fight.

        The Buffs query filters by the best player's source id, which only names
        that player inside their own report. A consolidated build's report_code,
        fight_id and window come from the first instance of the group, which is
        another report for about half of all builds, so they are not used for the
        query (beads n76). Returns None when the player has no report code.
        """
        player = build.best_player
        if not player or not player.report_code:
            return None
        start, end = player.fight_start_time, player.fight_end_time
        if (start is None or end is None) and (
            player.report_code == build.report_code and player.fight_id == build.fight_id
        ):
            # Older objects have no window of their own; the build's is the
            # same fight's here. Otherwise fightIDs alone select the fight.
            start, end = build.fight_start_time, build.fight_end_time
        return player.report_code, player.fight_id, start, end

    def _read_buffs_table(
        self,
        player: PlayerBuild,
        table_data: Optional[Dict[str, Any]],
        source_id: Optional[int],
        start_time: Optional[int],
        end_time: Optional[int],
    ) -> Tuple[Optional[str], Optional[List[str]]]:
        """(mundus, class_masteries) from one player's Buffs table.

        A malformed table costs only this player: the part that fails to parse
        is logged and returned as None (not checked), and the scan goes on.
        Masteries are read only when the query was filtered to the player's
        source id. Without one, get_player_buffs_table returns every friendly
        player's buffs, and a same-class ally's always-on passives would be
        credited to this player, so masteries stay None.
        """
        character_name = player.character_name
        try:
            auras = (table_data or {}).get('auras') or []
            mundus_stone = ESOLogsAPIClient.mundus_from_auras(auras)
        except Exception as e:
            logger.warning(f"✗ Malformed Buffs table for {character_name}; mundus not read: {e!r}")
            return None, None

        if not source_id:
            logger.info(f"No source id for {character_name}; Class Masteries not checked")
            return mundus_stone, None
        try:
            window = (end_time - start_time) if (start_time and end_time) else None
            masteries = class_masteries_from_buffs(
                table_data, self._mastery_passives(player.class_name), window
            )
        except Exception as e:
            logger.warning(f"✗ Malformed Buffs table for {character_name}; Class Masteries not read: {e!r}")
            masteries = None
        return mundus_stone, masteries

    async def fetch_mundus_for_builds(
        self,
        builds: List[CommonBuild]
    ) -> None:
        """
        Fetch mundus stones and always-on Class Masteries for publishable builds only.
        This is much more efficient than querying for every build during fight processing.

        One Buffs query per best player, made in that player's own report and
        fight; the mundus and the mastery passives both come from its auras.
        Results are shared with other builds whose best player is the same
        character in the same report (see _character_key).

        Args:
            builds: List of consolidated builds that meet publishing thresholds
        """
        if not builds:
            return

        logger.info(f"Fetching mundus and mastery data for {len(builds)} publishable builds (optimized)")

        # (report_code, character_name) -> (mundus, class_masteries) from a query
        # that found a mundus; shared with the same character's other builds.
        character_buffs: Dict[Tuple[str, str], Tuple[str, Optional[List[str]]]] = {}
        successful_queries = 0
        failed_queries = 0
        skipped_queries = 0

        for build in builds:
            player = build.best_player
            if not player:
                continue
            character_name = player.character_name

            # Skip if this player was already checked (e.g. the same player
            # object is the best player of an earlier build in this list)
            if player.mundus and player.class_masteries is not None:
                skipped_queries += 1
                continue

            key = self._character_key(player)

            # If we've already queried this character in this report, use their result
            if key in character_buffs:
                mundus_stone, masteries = character_buffs[key]
                self._apply_buff_result(player, mundus_stone, masteries)
                logger.info(f"→ Copied mundus '{mundus_stone}' and masteries {masteries} to {character_name} for {build.boss_name}")
                skipped_queries += 1
                continue

            target = self._buff_query_target(build)
            if target is None:
                logger.warning(f"✗ No report code for best player {character_name} of {build.build_slug}; mundus not queried")
                failed_queries += 1
                continue
            report_code, fight_id, start_time, end_time = target

            try:
                source_id = player.player_id
                logger.info(f"Querying buffs for {character_name} (report {report_code}, fight {fight_id}, source ID: {source_id})")

                table_data = await self.api_client.get_player_buffs_table(
                    report_code=report_code,
                    fight_ids=[fight_id] if fight_id else [],
                    player_name=character_name,
                    start_time=start_time,
                    end_time=end_time,
                    source_id=source_id
                )
            except Exception as e:
                logger.warning(f"Failed to get mundus data for {character_name}: {e}")
                # Don't store exception results - let other boss fights try
                failed_queries += 1
                continue

            mundus_stone, masteries = self._read_buffs_table(
                player, table_data, source_id, start_time, end_time
            )
            self._apply_buff_result(player, mundus_stone, masteries)

            if mundus_stone:
                # Only store successful mundus results (not empty strings)
                character_buffs[key] = (mundus_stone, masteries)
                logger.info(f"✓ Found mundus stone for {character_name}: {mundus_stone}; masteries: {masteries}")
                successful_queries += 1
            else:
                # Don't store empty results - let other boss fights try
                logger.warning(f"✗ No mundus stone found for {character_name} in this fight (will try other bosses)")
                failed_queries += 1

        # Second pass: Copy successful results to builds that failed
        # This handles cases where a character fails on one boss but succeeds on another
        backfill_count = 0
        for build in builds:
            player = build.best_player
            if not player:
                continue
            key = self._character_key(player)

            # If this build lacks mundus (or masteries) but we found them for this character elsewhere in the report
            if key in character_buffs and (not player.mundus or player.class_masteries is None):
                mundus_stone, masteries = character_buffs[key]
                before = (player.mundus, player.class_masteries)
                self._apply_buff_result(player, mundus_stone, masteries)
                if (player.mundus, player.class_masteries) != before:
                    logger.info(f"→ Backfilled mundus '{mundus_stone}' and masteries {masteries} to {player.character_name} for {build.boss_name}")
                    backfill_count += 1

        with_masteries = sum(1 for b in builds if b.best_player and b.best_player.class_masteries)
        logger.info(
            f"Mundus fetch complete: {successful_queries} successful, "
            f"{failed_queries} failed, {skipped_queries} skipped (already had data), "
            f"{backfill_count} backfilled; {with_masteries} best players with Class Masteries"
        )

    async def get_publishable_builds(
        self,
        all_reports: Dict[str, List[TrialReport]]
    ) -> List[CommonBuild]:
        """
        Get all publishable builds (common builds that meet role-based thresholds).
        Consolidates builds with the same build_slug across multiple reports.
        
        Args:
            all_reports: Dictionary of trial reports
            
        Returns:
            List of common builds ready to publish
        """
        from collections import defaultdict
        
        # Group builds by (trial_name, boss_name, build_slug) to consolidate duplicates
        build_groups = defaultdict(list)
        
        for trial_name, reports in all_reports.items():
            for report in reports:
                # Get all common builds from this report (not filtered by threshold yet)
                for build in report.common_builds:
                    # For trash builds, consolidate across all fights by using a special key
                    if build.boss_name == "Trash Builds":
                        key = (build.trial_name, "Trash Builds", build.build_slug)
                    else:
                        key = (build.trial_name, build.boss_name, build.build_slug)
                    build_groups[key].append(build)
        
        # Consolidate builds with the same key
        consolidated_builds = []
        for (trial_name, boss_name, build_slug), builds in build_groups.items():
            # Merge all players from all builds with this slug
            all_players = []
            for build in builds:
                all_players.extend(build.all_players)
            
            # Find the best player across all instances: the top player of the
            # build's role by that role's own metric (HPS, CPM or DPS)
            best_player = select_best_player(all_players)
            
            # Preserve mundus (and masteries) from another instance of the same
            # character in the same report (e.g. the other trash fight) if available
            if not best_player.mundus or best_player.class_masteries is None:
                best_key = self._character_key(best_player)
                for player in all_players:
                    if (player is not best_player
                            and self._character_key(player) == best_key
                            and player.mundus):
                        self._apply_buff_result(best_player, player.mundus, player.class_masteries)
                        logger.debug(f"Copied mundus '{player.mundus}' and masteries {player.class_masteries} to consolidated best player {best_player.character_name}")
                        break

            # Count unique reports
            unique_reports = set(player.report_code for player in all_players if player.report_code)

            # Fight context comes from the first build instance. It is NOT the
            # best player's fight when they came from another report; the buff
            # query uses the best player's own report and fight instead.
            first_build = builds[0]
            
            # Create consolidated build
            consolidated = CommonBuild(
                build_slug=build_slug,
                subclasses=first_build.subclasses.copy(),
                subclasses_padded=list(best_player.subclasses_padded),
                sets=first_build.sets.copy(),
                count=len(all_players),
                report_count=len(unique_reports),
                best_player=best_player,
                all_players=all_players,
                trial_name=trial_name,
                boss_name=boss_name,
                fight_id=first_build.fight_id,
                update_version=first_build.update_version,
                report_code=first_build.report_code,
                fight_start_time=first_build.fight_start_time,
                fight_end_time=first_build.fight_end_time
            )
            
            # Add all consolidated builds (we'll filter by threshold later with DPS fallback)
            consolidated_builds.append(consolidated)
        
        # Sort by count (most popular first)
        consolidated_builds.sort(key=lambda x: x.count, reverse=True)
        
        # Apply threshold filtering with DPS fallback logic
        consolidated_builds = self._apply_threshold_with_dps_fallback(consolidated_builds)
        
        logger.info(f"Found {len(consolidated_builds)} publishable builds after consolidation")
        
        # Apply fallback mechanism for roles with insufficient representation
        consolidated_builds = await self._apply_role_fallback(all_reports, consolidated_builds)
        
        # Filter trash builds to only include DPS
        filtered_builds = []
        for build in consolidated_builds:
            if build.boss_name == "Trash Builds":
                # Only include DPS builds for trash
                if build.best_player and build.best_player.role.lower() == 'dps':
                    filtered_builds.append(build)
            else:
                # Include all roles for boss fights
                filtered_builds.append(build)
        
        consolidated_builds = filtered_builds
        
        # Fetch mundus data for publishable builds only (optimized!)
        await self.fetch_mundus_for_builds(consolidated_builds)
        
        return consolidated_builds
    
    def _apply_threshold_with_dps_fallback(self, builds: List[CommonBuild]) -> List[CommonBuild]:
        """
        Apply threshold filtering with DPS fallback logic.
        
        For DPS builds: If no builds meet the 5+ threshold for a trial/boss,
        include all builds with the highest occurrence count available.
        
        For tank/healer builds: Keep standard threshold (2+ occurrences).
        """
        from collections import defaultdict
        
        # Group builds by (trial_name, boss_name) to apply logic per fight
        builds_by_fight = defaultdict(list)
        for build in builds:
            key = (build.trial_name, build.boss_name)
            builds_by_fight[key].append(build)
        
        publishable_builds = []
        
        for (trial_name, boss_name), fight_builds in builds_by_fight.items():
            # Separate builds by role
            dps_builds = []
            other_builds = []
            
            for build in fight_builds:
                if not build.best_player:
                    continue
                    
                role = build.best_player.role.lower()
                if role == 'dps':
                    dps_builds.append(build)
                else:  # tank, healer, or unknown
                    other_builds.append(build)
            
            # Process DPS builds with fallback logic
            if dps_builds:
                # Check if any DPS builds meet the 5+ threshold
                threshold_meeting_dps = [b for b in dps_builds if b.count >= 5]
                
                if threshold_meeting_dps:
                    # Include all builds that meet threshold
                    publishable_builds.extend(threshold_meeting_dps)
                    logger.debug(f"{trial_name} - {boss_name}: Found {len(threshold_meeting_dps)} DPS builds meeting 5+ threshold")
                else:
                    # No builds meet threshold - find max occurrence count and include all with that count
                    max_count = max((b.count for b in dps_builds), default=0)
                    if max_count > 0:
                        max_count_builds = [b for b in dps_builds if b.count == max_count]
                        publishable_builds.extend(max_count_builds)
                        logger.info(f"{trial_name} - {boss_name}: No DPS builds meet 5+ threshold, using {len(max_count_builds)} build(s) with max occurrence count ({max_count})")
            
            # Process other builds (tank/healer) with standard threshold
            for build in other_builds:
                if build.meets_threshold():
                    publishable_builds.append(build)
        
        return publishable_builds
    
    async def _apply_role_fallback(
        self,
        all_reports: Dict[str, List[TrialReport]],
        consolidated_builds: List[CommonBuild]
    ) -> List[CommonBuild]:
        """
        Apply fallback mechanism for roles with insufficient representation.
        If a fight has < 2 players of a specific role, grab up to two example
        characters, best first by the role's metric, from the highest-ranked
        report of that fight that has players in the role whose builds the
        fight does not already list.
        """
        from collections import defaultdict
        
        # Group builds by (trial_name, boss_name) to check role representation per fight
        builds_by_fight = defaultdict(list)
        for build in consolidated_builds:
            key = (build.trial_name, build.boss_name)
            builds_by_fight[key].append(build)
        
        # Check each fight for role representation
        fallback_builds = []
        for (trial_name, boss_name), builds in builds_by_fight.items():
            # Count roles in this fight
            role_counts = defaultdict(int)
            for build in builds:
                if build.best_player:
                    role = build.best_player.role.lower()
                    role_counts[role] += build.count

            # A fight has one page per build slug, so a fallback must not reuse a
            # slug the fight already lists (e.g. a healer counted in a DPS build
            # of the same slug) or another fallback's slug
            taken_slugs = {build.build_slug for build in builds}

            # Check if we need fallback for healers or tanks
            for role in ['healer', 'tank']:
                if role_counts[role] < 2:
                    logger.info(f"Fight {trial_name} - {boss_name} has only {role_counts[role]} {role}s, applying fallback")

                    # The highest-ranked report of this fight that has players in
                    # the role whose builds the fight does not list yet.
                    # scan_all_trials appends each trial's reports in leaderboard
                    # rank order (get_top_logs order), so it is the first.
                    source_report, role_players = None, []
                    for report in all_reports.get(trial_name, []):
                        if report.boss_name != boss_name:
                            continue
                        role_players = [
                            player for player in report.all_players
                            if (player.role or "").lower() == role
                            and player.get_build_slug() not in taken_slugs
                        ]
                        if role_players:
                            source_report = report
                            break

                    if not source_report:
                        logger.info(f"No scanned report of {trial_name} - {boss_name} has a {role} with an unlisted build; no fallback")
                        continue

                    # Up to two examples with different builds, strongest first by
                    # the role's own metric (HPS or CPM)
                    added = 0
                    for player in sorted(role_players, key=role_rank_key):
                        if added == 2:
                            break
                        if player.get_build_slug() in taken_slugs:
                            continue
                        fallback_build = self._create_fallback_build(player, source_report)
                        if fallback_build:
                            taken_slugs.add(fallback_build.build_slug)
                            fallback_builds.append(fallback_build)
                            added += 1
                            logger.info(f"Added fallback {role} build: {player.character_name}")
        
        # Combine original builds with fallback builds
        all_builds = consolidated_builds + fallback_builds
        
        # Sort by count (most popular first), with fallback builds at the end
        all_builds.sort(key=lambda x: (x.count, x.trial_name, x.boss_name), reverse=True)
        
        logger.info(f"Added {len(fallback_builds)} fallback builds, total: {len(all_builds)}")
        return all_builds
    
    def _create_fallback_build(self, player: 'PlayerBuild', report: 'TrialReport') -> Optional['CommonBuild']:
        """Create a fallback CommonBuild from a single player."""
        try:
            # Generate build slug for this player
            build_slug = player.get_build_slug()
            
            # The same signature sets a normal build of this player would list
            sets_list = BuildAnalyzer.signature_sets(player)

            # Create a CommonBuild with count=1 to indicate it's a fallback
            fallback_build = CommonBuild(
                build_slug=build_slug,
                subclasses=player.subclasses.copy(),
                subclasses_padded=list(player.subclasses_padded),
                sets=sets_list,
                count=1,  # Mark as fallback
                report_count=1,
                best_player=player,
                all_players=[player],
                trial_name=report.trial_name,
                boss_name=report.boss_name,
                fight_id=report.fight_id,
                fight_start_time=report.fight_start_time or 0,
                fight_end_time=report.fight_end_time or 0,
                update_version=report.update_version,
                report_code=report.report_code
            )
            
            return fallback_build
        except Exception as e:
            logger.error(f"Error creating fallback build for {player.character_name}: {e}")
            return None
    
    @staticmethod
    def _names_listed_boss(fight_name: Optional[str], trial_bosses: List[str]) -> bool:
        """Return True when a fight's name contains a listed boss name as whole
        " / "-separated part(s), e.g. Lucent Citadel's Xoryn run-up
        "Xoryn / Defense Prism / Baron Rize" (no difficulty) names Xoryn and
        Defense Prism. Such a fight is a boss encounter, not trash."""
        padded = f" / {fight_name or ''} / "
        return any(f" / {boss} / " in padded for boss in trial_bosses)

    def _get_trash_fights(
        self,
        report_data: Dict[str, Any],
        trial_name: str,
        boss_fight_ids: Optional[Set[int]] = None
    ) -> List[Dict[str, Any]]:
        """
        Get trash fights between first and last known boss for the trial.
        Returns list of fight dicts sorted by duration.

        A fight is trash only if it has no difficulty, is not a wipe, is not in
        boss_fight_ids (fights the report publishes for a boss, including the
        Xoryn run-up standing in as Defense Prism), and, in Lucent Citadel only,
        its name does not name a listed boss of the trial (see
        _names_listed_boss). The name rule is limited to Lucent Citadel, the
        one trial with composite boss-encounter fights without a difficulty
        (the Xoryn run-ups); elsewhere a trash pull named after a boss (for
        example adds logged under the boss's name) stays trash.
        """
        boss_fight_ids = boss_fight_ids or set()
        # Skip trials with insignificant/no trash
        if trial_name in ['Asylum Sanctorium', 'Cloudrest']:
            return []
        
        fights = report_data.get('fights', [])
        
        # Load boss order from trial_bosses.json
        import json
        import os
        
        # Get the path to trial_bosses.json
        current_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
        bosses_file = os.path.join(current_dir, 'data', 'trial_bosses.json')
        
        try:
            with open(bosses_file, 'r') as f:
                bosses_data = json.load(f)
                trial_bosses = bosses_data.get('trial_bosses', {}).get(trial_name, [])
        except (FileNotFoundError, KeyError):
            logger.warning(f"Could not load boss data for {trial_name}, skipping trash filtering")
            return []
        
        if not trial_bosses:
            logger.warning(f"No boss data found for {trial_name}, skipping trash filtering")
            return []
        
        # Find first and last boss fight IDs in this report
        first_boss_name = trial_bosses[0]
        last_boss_name = trial_bosses[-1]
        
        first_boss_fight_id = None
        last_boss_fight_id = None
        
        for fight in fights:
            fight_name = fight.get('name', '')
            if fight_name == first_boss_name and fight.get('difficulty'):
                first_boss_fight_id = fight.get('id')
            elif fight_name == last_boss_name and fight.get('difficulty'):
                last_boss_fight_id = fight.get('id')
        
        if first_boss_fight_id is None or last_boss_fight_id is None:
            logger.warning(f"Could not find boss bounds for {trial_name} (first: {first_boss_name}, last: {last_boss_name}), skipping trash filtering")
            return []
        
        # Filter trash fights to only those between first and last boss
        trash_fights = []
        for fight in fights:
            fight_id = fight.get('id')
            # Trash fights don't have difficulty field and should be kills
            # AND must be between first and last boss fight IDs
            if (not fight.get('difficulty') and
                fight.get('kill') is not False and
                first_boss_fight_id <= fight_id <= last_boss_fight_id):
                duration = fight.get('endTime', 0) - fight.get('startTime', 0)
                # Log every exclusion so a real scan shows which fights the
                # rules drop (builds.json does not keep trash fight names)
                if fight_id in boss_fight_ids:
                    logger.info(f"Trash: skipping fight {fight_id} '{fight.get('name')}' "
                                f"({duration / 1000:.1f}s): published for a boss")
                    continue
                if (trial_name == "Lucent Citadel"
                        and self._names_listed_boss(fight.get('name'), trial_bosses)):
                    logger.info(f"Trash: skipping fight {fight_id} '{fight.get('name')}' "
                                f"({duration / 1000:.1f}s): names a listed boss of {trial_name}")
                    continue
                trash_fights.append({
                    'id': fight_id,
                    'name': fight.get('name', 'Trash'),
                    'duration': duration,
                    'fight': fight
                })
        
        logger.info(f"Found {len(trash_fights)} trash fights between {first_boss_name} and {last_boss_name} for {trial_name}")
        return sorted(trash_fights, key=lambda x: x['duration'])
    
    def _select_representative_trash_fights(
        self, 
        trash_fights: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """
        Select median and longest trash fights for analysis.
        Returns up to 2 fights (median and longest).
        """
        if not trash_fights:
            return []
        
        if len(trash_fights) == 1:
            return [trash_fights[0]]
        
        # Get median (middle fight by duration)
        median_idx = len(trash_fights) // 2
        median_fight = trash_fights[median_idx]
        
        # Get longest
        longest_fight = trash_fights[-1]
        
        # Return both if different, otherwise just one
        if median_fight['id'] != longest_fight['id']:
            return [median_fight, longest_fight]
        return [median_fight]
    
    async def close(self):
        """Close the API client connection."""
        if self.api_client:
            await self.api_client.close()
