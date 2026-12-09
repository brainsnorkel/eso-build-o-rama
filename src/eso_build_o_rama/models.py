"""
Data models for ESO Build-O-Rama.
"""

import logging
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)


# Mapping from ESO class name (as returned by API 'type' field) to skill line abbreviations
CLASS_SKILL_LINES = {
    "Dragonknight": {"ardent", "draconic", "earthen"},
    "Sorcerer": {"dark", "daedric", "storm"},
    "Nightblade": {"ass", "shadow", "siphon"},
    "Templar": {"spear", "dawn", "resto"},
    "Warden": {"animal", "green", "winter"},
    "Necromancer": {"grave", "bone", "living"},
    "Arcanist": {"herald", "curative", "soldier"},
}


def normalize_class_name(name: str) -> str:
    """Map an ESO Logs class name to its CLASS_SKILL_LINES key, case-insensitively.

    ESO Logs returns e.g. "DragonKnight" while CLASS_SKILL_LINES uses "Dragonknight".
    Empty input returns "Unknown"; unrecognised input is stripped and title-cased.
    """
    if not name or not name.strip():
        return "Unknown"
    key = name.strip().lower()
    for canonical in CLASS_SKILL_LINES:
        if canonical.lower() == key:
            return canonical
    return name.strip().title()


# Skill line abbreviation (lowercase, as stored in `subclasses`) -> display name.
# 'x' marks a line that could not be detected (u48-u50 data).
SUBCLASS_FULL_NAMES = {
    "animal": "Animal Companions", "ardent": "Ardent Flame",
    "ass": "Assassination", "bone": "Bone Tyrant",
    "curative": "Curative Runeforms", "daedric": "Daedric Summoning",
    "dark": "Dark Magic", "dawn": "Dawn's Wrath",
    "draconic": "Draconic Power", "earthen": "Earthen Heart",
    "grave": "Grave Lord", "green": "Green Balance",
    "herald": "Herald of the Tome", "living": "Living Death",
    "resto": "Restoring Light", "shadow": "Shadow",
    "siphon": "Siphoning", "soldier": "Soldier of Apocrypha",
    "spear": "Aedric Spear", "storm": "Storm Calling",
    "winter": "Winter's Embrace", "x": "Unknown",
}

# Short (first-word) names used in tables.
SUBCLASS_SHORT_NAMES = {
    "animal": "Animal", "ardent": "Ardent", "ass": "Assassination",
    "bone": "Bone", "curative": "Curative", "daedric": "Daedric",
    "dark": "Dark", "dawn": "Dawn's", "draconic": "Draconic",
    "earthen": "Earthen", "grave": "Grave", "green": "Green",
    "herald": "Herald", "living": "Living", "resto": "Restoring",
    "shadow": "Shadow", "siphon": "Siphoning", "soldier": "Soldier",
    "spear": "Aedric", "storm": "Storm", "winter": "Winter's",
    "x": "Unknown",
}

# Canonical order of the 21 class lines: class blocks in CLASS_SKILL_LINES order
# (DK, Sorcerer, Nightblade, Templar, Warden, Necromancer, Arcanist), lines in
# the order the game lists them.
CLASS_LINE_ORDER = (
    "ardent", "draconic", "earthen",
    "dark", "daedric", "storm",
    "ass", "shadow", "siphon",
    "spear", "dawn", "resto",
    "animal", "green", "winter",
    "grave", "bone", "living",
    "herald", "curative", "soldier",
)


def subclass_display_name(abbreviation: str, abbreviated: bool = False) -> str:
    """Display name for a stored skill line abbreviation (e.g. 'Ass' -> 'Assassination')."""
    names = SUBCLASS_SHORT_NAMES if abbreviated else SUBCLASS_FULL_NAMES
    return names.get(abbreviation.lower(), abbreviation.title())


def _canonical_line_key(abbreviation: str):
    """Sort key placing class lines in CLASS_LINE_ORDER; unknown lines last, by name."""
    key = abbreviation.lower()
    if key in CLASS_LINE_ORDER:
        return (0, CLASS_LINE_ORDER.index(key), "")
    return (1, 0, subclass_display_name(abbreviation))


class Role(Enum):
    """Player roles in ESO."""
    TANK = "tank"
    HEALER = "healer"
    DPS = "dps"


class Difficulty(Enum):
    """Trial difficulty levels."""
    NORMAL = 1
    VETERAN = 2
    HARDMODE = 3


@dataclass
class GearPiece:
    """Represents a single piece of gear."""
    slot: str  # e.g., "head", "chest", "main_hand"
    item_id: Optional[int] = None
    item_name: str = ""
    set_id: Optional[int] = None
    set_name: str = ""
    trait: str = ""
    trait_id: Optional[int] = None  # Store the original trait ID from API
    enchantment: str = ""
    enchant_id: Optional[int] = None  # Store the original enchant ID from API
    quality: str = ""
    level: int = 0
    bar: int = 1  # Which bar this piece is equipped on (1 or 2)
    armor_weight: str = ""  # H, M, L for armor pieces (slots 0-6)


@dataclass
class Ability:
    """Represents an ability on the action bar."""
    ability_id: Optional[int] = None
    ability_name: str = ""
    slot: int = 0  # 0-11 for each bar
    bar: int = 1  # 1 or 2
    skill_line: str = ""
    ability_icon: str = ""  # Icon filename from ESO Logs (e.g., "ability_nightblade_005_b")
    morph: str = ""  # e.g., "Morph1", "Morph2"


@dataclass
class PlayerBuild:
    """Represents a player's complete build."""
    # Player info
    player_name: str = ""
    character_name: str = ""
    player_id: Optional[int] = None
    character_id: Optional[int] = None
    source_id: Optional[int] = None  # ESO Logs source ID for linking to player summary
    class_name: str = ""
    role: str = ""  # dps, healer, tank
    
    # Performance
    dps: float = 0.0
    dps_percentage: float = 0.0
    healing: float = 0.0
    healing_percentage: float = 0.0
    crowd_control: float = 0.0  # For tanks - casts per minute (CPM)
    
    # Build components
    gear: List[GearPiece] = field(default_factory=list)
    abilities_bar1: List[Ability] = field(default_factory=list)
    abilities_bar2: List[Ability] = field(default_factory=list)
    
    # Analysis results
    subclasses: List[str] = field(default_factory=list)  # e.g., ["Ass", "Herald", "Ardent"]
    # Subset of `subclasses` that no slotted ability proved: filled in from the
    # player's class-native lines so every build has three (see GAME_ASSET_BUNDLE.md).
    subclasses_padded: List[str] = field(default_factory=list)
    sets_equipped: Dict[str, int] = field(default_factory=dict)  # set_name -> count
    sets_bar1: Dict[str, int] = field(default_factory=dict)
    sets_bar2: Dict[str, int] = field(default_factory=dict)
    
    # Buffs and CP
    mundus: str = ""
    # Class Mastery passive names seen as always-on buffs on the player.
    # None = never checked (scanned before masteries were read); [] = checked, none seen.
    # Proc masteries only show when they fire, so [] does not mean "has none".
    class_masteries: Optional[List[str]] = None
    champion_points: List[str] = field(default_factory=list)  # Blue CP abilities
    
    # Metadata
    report_code: str = ""
    fight_id: int = 0
    # Window (ms) of this player's own fight, for the per-player Buffs query.
    # None = not recorded (data scanned before the window was stored).
    fight_start_time: Optional[int] = None
    fight_end_time: Optional[int] = None
    fight_name: str = ""
    trial_name: str = ""
    boss_name: str = ""
    player_url: str = ""

    def get_primary_metric(self) -> float:
        """
        Get the primary performance metric for this player based on role.
        Returns HPS for healers, CPM (casts per minute) for tanks (if available), DPS for all others.
        """
        if self.role.lower() == "healer" and self.healing > 0:
            return self.healing
        elif self.role.lower() == "tank" and self.crowd_control > 0:
            return self.crowd_control
        return self.dps
    
    def get_primary_metric_name(self) -> str:
        """
        Get the name of the primary metric for this player based on role.
        Returns 'HPS' for healers, 'CPM' (casts per minute) for tanks (if available), 'DPS' for all others.
        """
        if self.role.lower() == "healer" and self.healing > 0:
            return "HPS"
        elif self.role.lower() == "tank" and self.crowd_control > 0:
            return "CPM"
        return "DPS"

    def display_handle(self) -> str:
        """The @handle to show, or '' for anonymous players.

        ESO Logs reports anonymous players as 'nil' (any case). player_name
        already carries the '@', so it is returned unchanged.
        """
        name = self.player_name or ""
        if not name.strip() or name.strip().lower() == "nil":
            return ""
        return name

    def identity_key(self) -> str:
        """Who this entry is, for counting different players: the @handle, or
        for an anonymous player the report and character name (ESO Logs numbers
        anonymous names per report, so the same name in two reports is two
        people). The build page's template uses the same key."""
        return self.display_handle() or f"~{self.report_code or ''}|{self.character_name or ''}"

    def get_build_slug(self) -> str:
        """Generate a build slug for identification."""
        # Sort subclasses alphabetically
        sorted_subclasses = sorted(self.subclasses) if self.subclasses else ["x", "x", "x"]
        subclass_slug = "-".join(sorted_subclasses).lower()
        
        # Get the two most common sets
        sorted_sets = sorted(self.sets_equipped.items(), key=lambda x: x[1], reverse=True)
        set_slugs = []
        for set_name, count in sorted_sets[:2]:
            if count >= 4:  # Only include if it's a meaningful set
                # Convert set name to slug format
                slug = set_name.lower().replace(" ", "-").replace("'", "")
                set_slugs.append(slug)
        
        # Sort set slugs alphabetically for consistent ordering
        set_slugs.sort()
        
        # Pad with empty strings if needed
        while len(set_slugs) < 2:
            set_slugs.append("unknown")
        
        return f"{subclass_slug}-{'-'.join(set_slugs)}"


# PlayerBuild field holding each role's primary metric (see get_primary_metric).
ROLE_METRIC_FIELD = {"healer": "healing", "tank": "crowd_control"}


def role_rank_key(player: PlayerBuild) -> tuple:
    """Sort key putting the stronger of two same-role players first.

    Ranks by the role's primary metric (HPS for healers, CPM for tanks, DPS
    for everyone else), then by DPS, then by character name, so ties resolve
    the same way on every run. A healer or tank without their own figure ranks
    below one who has it, instead of being compared on DPS.
    """
    metric = getattr(player, ROLE_METRIC_FIELD.get((player.role or "").lower(), "dps")) or 0
    return (-metric, -(player.dps or 0), player.character_name or "")


def select_best_player(players: List[PlayerBuild]) -> Optional[PlayerBuild]:
    """A build's best (model) player, whom its pages, social card and mundus query describe.

    The build's role is its highest-DPS player's role, the rule builds have
    always been classified by, so no build changes role or threshold. The
    best player is the top player of that role by role_rank_key. None when
    there are no players.
    """
    if not players:
        return None
    role = (max(players, key=lambda p: p.dps or 0).role or "").lower()
    return min((p for p in players if (p.role or "").lower() == role), key=role_rank_key)


def countable_players(build) -> list:
    """build.all_players if it is the whole list, else []. A list whose length
    differs from build.count (players that failed to load, a trimmed fixture)
    cannot be counted, so callers fall back to the stored counts. Shared by the
    Top Builds totals, the pages' player counts and the mythic share, so they
    never disagree. (CommonBuild sets an unset count to its list's length;
    0 here only reaches duck-typed stand-ins.)"""
    players = list(getattr(build, "all_players", None) or [])
    count = int(getattr(build, "count", 0) or 0)
    return players if count in (0, len(players)) else []


def distinct_player_count(build) -> Optional[int]:
    """How many different players used the build: the players of
    countable_players(build), each counted once by PlayerBuild.identity_key
    (a player with several entries is one player). None when there is no
    whole list to count (an empty list, or one whose length is not
    build.count).

    It is a per-boss build's player count when the list is whole
    (PageGenerator._player_count falls back to build.count, and Top Builds
    builds use unique_players), and share_total takes a share's M from it.

    Never raises, because trial pages render without a try: a list it
    cannot read is logged as an error and counted as no list (None)."""
    try:
        keys = {player.identity_key() for player in countable_players(build)}
    except Exception as e:  # whatever the stored list holds, a page must still render
        name = build.build_slug if isinstance(build, CommonBuild) else type(build).__name__
        logger.error(f"Cannot count the players of {name!r}: {e!r}")
        return None
    return len(keys) or None


def share_total(build) -> Optional[int]:
    """The M of a "worn by N of M" share: distinct_player_count(build), or
    None when the share shows no counts. That is when the list cannot be
    counted, when the build is aggregated (Top Builds), and, by the
    one-player rule, when fewer than 2 different players used the build,
    since "worn by 1 of 1" says nothing about it. Every share takes its M
    from here (the mythic share and the build page's complete 2-piece set
    lines), so all of them follow one rule. Like distinct_player_count, it
    does not raise on a list it cannot read."""
    total = distinct_player_count(build)
    if total is None or total < 2 or getattr(build, "is_aggregated", False):
        return None
    return total


@dataclass
class CommonBuild:
    """Represents a build that appears frequently."""
    build_slug: str = ""
    subclasses: List[str] = field(default_factory=list)
    subclasses_padded: List[str] = field(default_factory=list)  # from the best player
    sets: List[str] = field(default_factory=list)
    count: int = 0
    report_count: int = 0
    best_player: Optional[PlayerBuild] = None
    all_players: List[PlayerBuild] = field(default_factory=list)
    
    # Metadata
    trial_name: str = ""
    boss_name: str = ""
    fight_id: int = 0
    update_version: str = ""
    report_code: str = ""  # Report code for mundus queries
    fight_start_time: int = 0  # Fight start time for mundus queries
    fight_end_time: int = 0  # Fight end time for mundus queries
    
    # Aggregation fields (for TL;DR feature)
    trials_appeared_in: List[str] = field(default_factory=list)  # List of trial names where this build appears
    is_aggregated: bool = False  # Flag to indicate this is cross-trial aggregation
    # Aggregated builds: count sums the entries of every boss (the ranking);
    # unique_players and report_count count each player and report once.
    # 0 = not counted (the parts had no player lists).
    unique_players: int = 0

    def __post_init__(self):
        # count is the build's entries. One never set (0, or None from a saved
        # file without it) is its stored players, so every reader (tables, sort
        # keys, Top Builds totals, meta lines) sees the same number.
        if not self.count:
            self.count = len(self.all_players or [])

    def get_display_name(self, abbreviated: bool = False) -> str:
        """
        Get a human-readable name for the build.
        
        Args:
            abbreviated: If True, show only first word of each skill line (e.g., "Ardent" instead of "Ardent Flame")
                        If False, show full skill line names
        """
        full_subclasses = [
            subclass_display_name(subclass, abbreviated) for subclass in self.subclasses
        ]
        
        # Sort subclasses alphabetically for consistent display
        full_subclasses.sort()
        
        # Role information is now shown via icon, not in parentheses
        return " / ".join(full_subclasses)
    
    def get_display_parts(self, abbreviated: bool = False) -> list:
        """
        Get subclass display names with base-class annotation.

        Returns:
            Sorted list of (display_name, is_base_class, is_padded) tuples. A padded
            line was not proven by any slotted ability and was filled in from the
            player's class (see PlayerBuild.subclasses_padded).
        """
        # Determine base class skill lines from best_player
        base_class_abbrevs = set()
        if self.best_player and self.best_player.class_name:
            base_class_abbrevs = CLASS_SKILL_LINES.get(
                normalize_class_name(self.best_player.class_name), set()
            )

        padded = {p.lower() for p in self.get_padded_subclasses()}
        parts = []
        for subclass in self.subclasses:
            name = subclass_display_name(subclass, abbreviated)
            is_base = subclass.lower() in base_class_abbrevs
            parts.append((name, is_base, subclass.lower() in padded))

        parts.sort(key=lambda p: p[0])
        return parts

    def get_all_sets_used(self) -> List[str]:
        """Get a list of all unique sets used by players with this build."""
        all_sets = set()
        for player in self.all_players:
            if player.sets_equipped:
                all_sets.update(player.sets_equipped.keys())
        
        # Sort alphabetically and return as list
        return sorted(list(all_sets))
    
    def get_padded_subclasses(self) -> List[str]:
        """Class lines no slotted ability proved, from this build or its best player.

        The build-level list is a copy of the best player's; consolidation paths
        that construct a CommonBuild from players fall back to the player's list.
        """
        if self.subclasses_padded:
            return list(self.subclasses_padded)
        if self.best_player and self.best_player.subclasses_padded:
            return list(self.best_player.subclasses_padded)
        return []

    def get_class_summary(self) -> Dict[str, Any]:
        """The best player's base class and how this build uses its class lines.

        Describes the best (model) player only: older updates mix base classes
        within one build. Keys:
            base_class: display class name ('Dragonknight'); 'Unknown' when absent.
            known_class: base_class is one of the seven classes.
            state: 'unknown_class'  class not recognised, so lines cannot be judged
                   'subclassed'     a non-native line is slotted (padding may coexist)
                   'partial'        no borrowed line, but a line was not detected
                                    ('x', or fewer than three lines stored)
                   'none_slotted'   native lines only, every one of them padded
                   'pure_assumed'   native lines only, some of them padded
                   'pure'           native lines only, all proven by slotted abilities
            borrowed: full names of non-native lines, canonical order ([] when
                      the class is unknown).
            assumed: full names of padded lines, canonical order.
            lines: full names of every detected line ('x' excluded), sorted by
                   name as in get_display_parts.
            masteries: best player's class_masteries; [] when None or missing.
            missing: number of undetected lines, 3 - len(detected) (min 0):
                     0 for a full build, 1 for ['Herald', 'x', 'Curative'],
                     2 for ['Herald', 'x', 'x'], 3 for ['x', 'x', 'x'] or [].
        """
        player = self.best_player
        base_class = normalize_class_name(player.class_name if player else "")
        native = CLASS_SKILL_LINES.get(base_class)
        known_class = native is not None

        subclasses = [s for s in (self.subclasses or []) if s]
        detected: List[str] = []
        for subclass in subclasses:
            key = subclass.lower()
            if key != "x" and key not in {d.lower() for d in detected}:
                detected.append(subclass)
        missing = max(0, 3 - len(detected))

        padded = {p.lower() for p in self.get_padded_subclasses() if p}
        assumed = [s for s in detected if s.lower() in padded]
        borrowed = [s for s in detected if s.lower() not in native] if known_class else []

        if not known_class:
            state = "unknown_class"
        elif borrowed:
            state = "subclassed"
        elif missing:
            state = "partial"
        elif detected and len(assumed) == len(detected):
            state = "none_slotted"
        elif assumed:
            state = "pure_assumed"
        else:
            state = "pure"

        masteries = getattr(player, "class_masteries", None) if player else None
        return {
            "base_class": base_class,
            "known_class": known_class,
            "state": state,
            "borrowed": [subclass_display_name(s) for s in sorted(borrowed, key=_canonical_line_key)],
            "assumed": [subclass_display_name(s) for s in sorted(assumed, key=_canonical_line_key)],
            "lines": sorted(subclass_display_name(s) for s in detected),
            "masteries": list(masteries or []),
            "missing": missing,
        }

    def get_sorted_sets(self) -> List[str]:
        """Get the main sets for this build, sorted alphabetically."""
        return sorted(self.sets) if self.sets else []
    
    def meets_threshold(self) -> bool:
        """Check if this build meets the minimum occurrence threshold for its role."""
        if not self.best_player:
            return False
        
        role = self.best_player.role.lower()
        
        # Special threshold for trash builds - same threshold as boss fights
        if self.boss_name == "Trash Builds":
            if role in ['tank', 'healer']:
                return self.count >= 2  # Keep same threshold for tanks/healers
            else:  # DPS or unknown
                return self.count >= 5  # Same threshold as boss DPS builds
        
        # Different thresholds based on role for boss fights
        # Balanced threshold for tanks/healers - not too restrictive, not too permissive
        if role in ['tank', 'healer']:
            return self.count >= 2
        else:  # DPS or unknown
            return self.count >= 5


@dataclass
class TrialReport:
    """Represents a complete trial report analysis."""
    trial_name: str = ""
    boss_name: str = ""
    fight_id: int = 0
    # Fight window in ms; carried into role-fallback builds for mundus queries
    fight_start_time: Optional[int] = None
    fight_end_time: Optional[int] = None
    report_code: str = ""
    date: str = ""
    update_version: str = ""
    total_reports_analyzed: int = 0  # Total number of reports analyzed for this trial/boss
    
    # All players in the fight
    all_players: List[PlayerBuild] = field(default_factory=list)
    
    # Common builds found
    common_builds: List[CommonBuild] = field(default_factory=list)
    
    # Statistics
    total_players: int = 0
    dps_players: int = 0
    healer_players: int = 0
    tank_players: int = 0
    
    def get_unique_builds(self) -> List[CommonBuild]:
        """Get builds that meet the role-based threshold on entries (count): 2+ for tank/healer, 5+ for DPS."""
        return [build for build in self.common_builds if build.meets_threshold()]
