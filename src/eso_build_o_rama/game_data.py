"""
Game data tables imported from the ESO Log Tail asset bundle.

The bundle (see docs/GAME_ASSET_BUNDLE.md) is imported into data/game/<update>/ and
gives this site what it used to keep in hand-typed tables: which skill line an
ability id belongs to, which lines are class lines, the mundus boon ids,
ESO-Hub page paths for sets and mundus stones, and which complete 2-piece sets
a player's gear makes. Everything here is read-only and offline; when no bundle
has been imported, callers get None and fall back to the legacy name-based
behaviour.
"""

import json
import logging
import re
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
GAME_DATA_DIR = PROJECT_ROOT / "data" / "game"
UPDATE_CONFIG_FILE = PROJECT_ROOT / "data" / "update_config.json"
ESO_HUB_BASE = "https://eso-hub.com"

TABLE_FILES = ("abilities.json", "skill_lines.json", "mundus.json", "sets.json")

# Gear slots as stored in builds.json. Body and jewellery pieces count on every
# live bar; a bar's weapons count on that bar only. Other slots (slot_14 and
# slot_15 hold poisons) never count towards a set.
BODY_SLOTS = ("head", "chest", "shoulders", "belt", "hands", "legs", "feet", "neck", "ring1", "ring2")
JEWELLERY_SLOTS = ("neck", "ring1", "ring2")
WEAPON_BARS = {1: ("main_hand", "off_hand"), 2: ("backup_main_hand", "backup_off_hand")}
# Oakensoul Ring: its wearer cannot swap bars, so only bar 1 is live.
OAKENSOUL_SET_ID = 658

# A two-handed weapon counts as two pieces of its set. The weapon type is read
# from the English item name: whole words, any case, "Battle Axe" before "Axe".
TWO_HANDED_NOUNS = ("Inferno Staff", "Ice Staff", "Lightning Staff", "Restoration Staff",
                    "Greatsword", "Battle Axe", "Maul", "Bow")
_WEAPON_NOUNS = TWO_HANDED_NOUNS + ("Sword", "Axe", "Mace", "Dagger", "Shield")
_WEAPON_NOUN_RE = re.compile(r"\b(" + "|".join(map(re.escape, _WEAPON_NOUNS)) + r")\b", re.IGNORECASE)
_TWO_HANDED_LOWER = frozenset(noun.lower() for noun in TWO_HANDED_NOUNS)
_WEAPON_SLOTS = frozenset(slot for pair in WEAPON_BARS.values() for slot in pair)
_COUNTED_SLOTS = frozenset(BODY_SLOTS) | _WEAPON_SLOTS
_MONSTER_SLOTS = frozenset(("head", "shoulders"))
# complete_two_piece_sets sorts by kind in this order, then by name.
_KIND_ORDER = {"Monster": 0, "Arena": 1, "2-piece": 2}


def is_two_handed(item_name: Optional[str], off_hand_present: bool) -> bool:
    """Whether a main-hand weapon counts as two pieces of its set.

    True when the bar's off hand is absent and the item name has a two-handed
    noun (TWO_HANDED_NOUNS), or no weapon noun at all. False when the off hand
    is present (a two-hander cannot share its bar with one, so the off hand
    wins) or the name has only one-handed nouns (Sword, Axe, Mace, Dagger,
    Shield).
    """
    if off_hand_present:
        return False
    nouns = {noun.lower() for noun in _WEAPON_NOUN_RE.findall(item_name or "")}
    return not nouns or bool(nouns & _TWO_HANDED_LOWER)


def _gear_field(piece, name: str):
    """A gear piece's field: .get for a piece as stored in builds.json (a dict, or
    any other mapping), getattr for a models.GearPiece (getattr on a mapping would
    give the default)."""
    if isinstance(piece, Mapping):
        return piece.get(name)
    return getattr(piece, name, None)


def _gear_text(piece, name: str) -> str:
    """A gear piece's text field, with None read as ''."""
    value = _gear_field(piece, name)
    return value if isinstance(value, str) else str(value or "")


class GameData:
    """Lookup tables for one game update, loaded from data/game/<update>/."""

    def __init__(
        self,
        update: str,
        abilities: Dict[str, dict],
        skill_lines: Dict[str, dict],
        mundus: Dict[str, dict],
        sets: Dict[str, dict],
        manifest: Optional[dict] = None,
    ):
        self.update = update
        self.abilities = abilities          # "183006" -> {name, icon, skill_line, class, type, ...}
        self.skill_lines = skill_lines      # "Herald of the Tome" -> {category, class, ability_ids, ...}
        self.mundus = mundus                # "13940" -> {name, game_name, icon, esohub}
        self.sets = sets                    # "270" -> {name, type, max_equip, esohub, ...}
        self.manifest = manifest or {}

        # Scribed skills reach us with ESO Logs pseudo-ids; only the grimoire icon
        # identifies their (non-class) line.
        self.grimoire_lines: Dict[str, str] = {
            stem: line_name
            for line_name, line in skill_lines.items()
            for stem in (line.get("grimoire_icon_stems") or [])
        }
        # The 21 slottable class lines. The bundle also carries passive-only
        # "Class Mastery (<class>)" lines with category "class"; nothing in them
        # can be slotted, so they never count towards a build.
        self.class_lines: Dict[str, str] = {
            name: line.get("class")
            for name, line in skill_lines.items()
            if line.get("category") == "class" and not name.startswith("Class Mastery")
        }
        self._native_lines: Dict[str, List[str]] = {}
        for name, cls in self.class_lines.items():
            if cls:
                self._native_lines.setdefault(cls.lower(), []).append(name)
        for lines in self._native_lines.values():
            lines.sort()
        self._mundus_by_name = {entry.get("name", ""): entry for entry in mundus.values()}
        self._sets_by_name = {entry.get("name", "").lower(): entry for entry in sets.values()}
        # Lowercase set name -> set id (str), the first id of a name winning:
        # complete_two_piece_sets identifies a piece without a known id by name.
        self._set_ids_by_name: Dict[str, str] = {}
        for set_id, entry in sets.items():
            if isinstance(entry, dict) and entry.get("name"):
                self._set_ids_by_name.setdefault(entry["name"].lower(), str(set_id))
        # Mythic sets by id and by lowercase name. Only the table's type says
        # "mythic": four non-mythic sets also have max_equip 1.
        self._mythic_by_id: Dict[str, str] = {
            str(set_id): entry.get("name", "")
            for set_id, entry in sets.items()
            if isinstance(entry, dict) and entry.get("type") == "Mythic" and entry.get("name")
        }
        self._mythic_by_name: Dict[str, str] = {
            name.strip().lower(): name for name in self._mythic_by_id.values()
        }

    # ------------------------------------------------------------------ loading

    @staticmethod
    def available_updates() -> List[str]:
        """Update tags that have an imported bundle, oldest first."""
        if not GAME_DATA_DIR.is_dir():
            return []
        return sorted(
            p.name for p in GAME_DATA_DIR.iterdir()
            if p.is_dir() and all((p / f).is_file() for f in TABLE_FILES)
        )

    @staticmethod
    def _configured_update() -> Optional[str]:
        try:
            with open(UPDATE_CONFIG_FILE, encoding="utf-8") as fh:
                return json.load(fh).get("current_update") or None
        except (OSError, ValueError):
            return None

    @classmethod
    def load(cls, update: Optional[str] = None) -> Optional["GameData"]:
        """Load the tables for *update* (default: current_update from update_config.json).

        Falls back to the newest imported bundle when the requested update has none,
        and returns None when nothing has been imported at all.
        """
        available = cls.available_updates()
        if not available:
            logger.warning("No game data bundle under %s; skill lines and links use the legacy name tables",
                           GAME_DATA_DIR)
            return None
        wanted = update or cls._configured_update()
        chosen = wanted if wanted in available else available[-1]
        if wanted and chosen != wanted:
            logger.warning("No game data for %s; using %s", wanted, chosen)
        try:
            return _load_cached(chosen)
        except (OSError, ValueError) as e:
            logger.warning("Game data %s is unreadable (%s); using the legacy name tables", chosen, e)
            return None

    @classmethod
    def from_directory(cls, directory: Path, update: Optional[str] = None) -> "GameData":
        directory = Path(directory)
        tables = {}
        for filename in TABLE_FILES:
            with open(directory / filename, encoding="utf-8") as fh:
                data = json.load(fh)
            key = filename[:-5]
            tables[key] = data.get(key, data) if isinstance(data, dict) else data
        manifest = {}
        manifest_file = directory / "manifest.json"
        if manifest_file.is_file():
            with open(manifest_file, encoding="utf-8") as fh:
                manifest = json.load(fh)
        return cls(
            update=update or manifest.get("update") or directory.name,
            abilities=tables["abilities"],
            skill_lines=tables["skill_lines"],
            mundus=tables["mundus"],
            sets=tables["sets"],
            manifest=manifest,
        )

    # ------------------------------------------------------------------ lookups

    def ability(self, ability_id) -> Optional[dict]:
        if ability_id is None:
            return None
        return self.abilities.get(str(ability_id))

    def resolve(self, ability_id, icon: str = "") -> Tuple[bool, Optional[str]]:
        """(known, skill_line) for a slotted ability.

        known is True when the game id is in the table (even with no skill line,
        as for a mythic's granted skill) or the icon is a scribing grimoire's.
        skill_line may be a non-class line; use is_class_line().
        """
        entry = self.ability(ability_id)
        if entry is not None:
            return True, entry.get("skill_line")
        if icon:
            line = self.grimoire_lines.get(icon.lower())
            if line is not None:
                return True, line
        return False, None

    def skill_line_for(self, ability_id, icon: str = "") -> Optional[str]:
        """Skill line of a slotted ability, or None when unknown or line-less."""
        return self.resolve(ability_id, icon)[1]

    def is_class_line(self, skill_line: Optional[str]) -> bool:
        return bool(skill_line) and skill_line in self.class_lines

    def class_of_line(self, skill_line: str) -> Optional[str]:
        return self.class_lines.get(skill_line)

    def native_lines(self, class_name: str) -> List[str]:
        """The three class lines a character of *class_name* is born with (sorted).

        Case-insensitive because ESO Logs spells it "DragonKnight".
        """
        if not class_name:
            return []
        return list(self._native_lines.get(class_name.strip().lower(), []))

    def mundus_esohub_url(self, mundus_name: str) -> Optional[str]:
        entry = self._mundus_by_name.get(mundus_name)
        path = entry.get("esohub") if entry else None
        return f"{ESO_HUB_BASE}{path}" if path else None

    def set_esohub_url(self, set_name: str = "", set_id=None) -> Optional[str]:
        entry = None
        if set_id not in (None, 0, "0"):
            entry = self.sets.get(str(set_id))
        if entry is None and set_name:
            entry = self._sets_by_name.get(set_name.strip().lower())
        path = entry.get("esohub") if entry else None
        return f"{ESO_HUB_BASE}{path}" if path else None

    def mythic_name(self, set_id=None, set_name: str = "") -> Optional[str]:
        """Table name of the mythic set identified by *set_id*, else by *set_name*.

        Returns None when the set is not a mythic (or unknown). The id wins when
        it is present and known to the table; the name is matched case-insensitively.
        """
        if set_id not in (None, 0, "0", ""):
            key = str(set_id)
            if key in self._mythic_by_id:
                return self._mythic_by_id[key]
            if key in self.sets:
                return None
        if set_name and isinstance(set_name, str):
            return self._mythic_by_name.get(set_name.strip().lower())
        return None

    # ------------------------------------------------------- complete 2-piece sets

    def _known_set_id(self, set_id) -> bool:
        return set_id not in (None, 0, "0", "") and str(set_id) in self.sets

    def _canonical_set_id(self, piece) -> Optional[str]:
        """The set id (str) a piece counts towards, or None when its set is unknown.

        Its set_id when the table knows it; otherwise its set_name, matched exactly
        and then without a leading "Perfected " (case-insensitive). A perfected
        set folds into its unperfected id when the table has that entry, so the
        two count as one set.
        """
        set_id = _gear_field(piece, "set_id")
        key = str(set_id) if self._known_set_id(set_id) else None
        if key is None:
            name = _gear_text(piece, "set_name").strip().lower()
            if name:
                key = self._set_ids_by_name.get(name) or self._set_ids_by_name.get(name.removeprefix("perfected "))
        if key is None:
            return None
        unperfected = self.sets[key].get("unperfected_id")
        if unperfected and str(unperfected) in self.sets:
            return str(unperfected)
        return key

    def complete_two_piece_sets(self, gear) -> List[Dict[str, Any]]:
        """The 2-piece sets (max_equip 2 in the table) that *gear* completes on a live bar.

        *gear* is a list of models.GearPiece or of gear dicts as stored in
        builds.json (any mapping works). Display only: the result never feeds a
        build's slug, page names or thresholds. One dict per set:
            set_id  the unperfected set's id (str) whenever the table has that
                    entry, so a perfected piece and a normal one count as the same
                    set; otherwise the perfected set's own id
            name    that id's name in the table: "Perfected ..." only in the second
                    case, which no perfected set of the u51 table falls into
            kind    'Monster' (head and shoulders); 'Arena' (weapons of a set the
                    table types Arena or Trial: the Trial ones are the Asylum
                    weapons); '2-piece' for any other set
            family  'monster', 'weapon', 'jewellery' or 'mixed', from the slots the
                    set is worn in (the table types some monster sets None)
            bars    (front, back): whether the set is complete on bar 1 and bar 2
        Sorted Monster, Arena, 2-piece, then by name.

        A piece counts when its item_name is non-empty or its set_id is known (some
        stored pieces have an empty item_name). Body and jewellery pieces count on
        every live bar, a bar's weapons on that bar only, and a two-handed main hand
        counts 2 (is_two_handed). Oakensoul Ring in the neck or a ring slot leaves
        only bar 1 live. Slots other than BODY_SLOTS and the weapon slots are
        ignored. Reads only slot, item_name, set_id and set_name.
        """
        pieces = {}
        for piece in gear or []:
            slot = _gear_field(piece, "slot")
            if slot in _COUNTED_SLOTS:
                pieces[slot] = piece  # a repeated slot: the last piece wins

        def present(slot) -> bool:
            piece = pieces.get(slot)
            return piece is not None and (
                bool(_gear_text(piece, "item_name").strip()) or self._known_set_id(_gear_field(piece, "set_id"))
            )

        oakensoul = any(
            present(slot) and str(_gear_field(pieces[slot], "set_id")) == str(OAKENSOUL_SET_ID)
            for slot in JEWELLERY_SLOTS
        )
        live_bars = (1,) if oakensoul else (1, 2)
        counts: Dict[str, List[int]] = {}   # set id -> pieces on bar 1, bar 2
        worn_in: Dict[str, set] = {}        # set id -> slots it is worn in

        def add(slot, bars, weight):
            set_id = self._canonical_set_id(pieces[slot])
            if set_id is None:
                return
            tally = counts.setdefault(set_id, [0, 0])
            for bar in bars:
                tally[bar - 1] += weight
            worn_in.setdefault(set_id, set()).add(slot)

        for slot in BODY_SLOTS:
            if present(slot):
                add(slot, live_bars, 1)
        for bar in live_bars:
            main_hand, off_hand = WEAPON_BARS[bar]
            if present(main_hand):
                two_handed = is_two_handed(_gear_text(pieces[main_hand], "item_name"), present(off_hand))
                add(main_hand, (bar,), 2 if two_handed else 1)
            if present(off_hand):
                add(off_hand, (bar,), 1)

        complete = []
        for set_id, (front, back) in counts.items():
            entry = self.sets[set_id]
            bars = (front >= 2, back >= 2)
            if entry.get("max_equip") != 2 or not any(bars):
                continue
            slots = worn_in[set_id]
            if slots <= _MONSTER_SLOTS:
                family, kind = "monster", "Monster"
            elif slots <= _WEAPON_SLOTS:
                family = "weapon"
                kind = "Arena" if entry.get("type") in ("Arena", "Trial") else "2-piece"
            else:
                family = "jewellery" if slots <= set(JEWELLERY_SLOTS) else "mixed"
                kind = "2-piece"
            complete.append({"set_id": set_id, "name": entry.get("name") or "", "kind": kind,
                             "family": family, "bars": bars})
        complete.sort(key=lambda s: (_KIND_ORDER[s["kind"]], s["name"].lower(), s["set_id"]))
        return complete


@lru_cache(maxsize=4)
def _load_cached(update: str) -> GameData:
    data = GameData.from_directory(GAME_DATA_DIR / update, update=update)
    logger.info(
        "Loaded game data %s: %d abilities, %d skill lines, %d sets (client %s)",
        update, len(data.abilities), len(data.skill_lines), len(data.sets),
        data.manifest.get("game", {}).get("version", "unknown"),
    )
    return data
