"""
Skill-line detection, ESO-Hub links and complete 2-piece sets against the
imported game data bundle.

The fixture docs/handoff/referenced-abilities-u49-u50.json lists every ability
slotted by top players in the site's U49 and U50 data; the bundle under
data/game/u51 must resolve all of it (see docs/GAME_ASSET_BUNDLE.md section 1).

GameData.complete_two_piece_sets is checked on the research rule's 30 reference
cases and pinned on the tracked builds.json files (the u51 sample fixture and
every archived update), beside three guards that keep complete 2-piece sets out
of build identity (bead eso-build-o-rama-yzl; the fourth, the archive URL
contract, is in test_page_render.py).
"""

import collections
import copy
import json
import logging
import re
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.eso_build_o_rama.build_analyzer import BuildAnalyzer  # noqa: E402
from src.eso_build_o_rama.game_data import (  # noqa: E402
    ESO_HUB_BASE,
    OAKENSOUL_SET_ID,
    WEAPON_BARS,
    GameData,
    is_two_handed,
)
from src.eso_build_o_rama.models import Ability, CommonBuild, GearPiece, PlayerBuild  # noqa: E402
from src.eso_build_o_rama.subclass_analyzer import ESOSubclassAnalyzer  # noqa: E402
from src.eso_build_o_rama.data_store import DataStore  # noqa: E402
from src.eso_build_o_rama.page_generator import PageGenerator  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "docs" / "handoff" / "referenced-abilities-u49-u50.json"

CLASS_FAMILIES = (
    "ability_dragonknight", "ability_sorcerer", "ability_nightblade", "ability_templar",
    "ability_warden", "ability_necromancer", "ability_arcanist",
)
# Skills renamed in the 2026 class rework that the legacy name table does not know.
RENAMED = {
    28311: "Vibrant Shroud", 34727: "Healthy Offering", 186209: "Tidal Chakram",
    32785: "Heart of Flame", 20328: "Earthshield Mantle", 20496: "Chains of Dominance",
    31816: "Magma Fist", 20917: "Dragonfire Breath", 22259: "Ritual of Retribution",
    86130: "Ice Fortress",
}


@pytest.fixture(scope="module")
def game_data():
    data = GameData.load("u51")
    if data is None or data.update != "u51":
        pytest.skip("data/game/u51 bundle not imported")
    return data


@pytest.fixture(scope="module")
def fixture_rows():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["abilities"]


def test_bundle_has_the_21_class_lines(game_data):
    assert len(game_data.class_lines) == 21
    assert game_data.class_lines["Herald of the Tome"] == "Arcanist"
    assert game_data.native_lines("DragonKnight") == ["Ardent Flame", "Draconic Power", "Earthen Heart"]
    assert not any(name.startswith("Class Mastery") for name in game_data.class_lines)


def test_every_fixture_row_resolves(game_data, fixture_rows):
    # Resolved means the id is in the table (even with no skill line, as for a
    # mythic's granted skill such as Crypt Transfer) or the grimoire icon is known.
    unresolved = [
        (row["ability_id"], row["name"]) for row in fixture_rows
        if game_data.ability(row["ability_id"]) is None
        and game_data.skill_line_for(row["ability_id"], row["icon"]) is None
    ]
    assert unresolved == []


def test_class_icon_rows_map_to_class_lines(game_data, fixture_rows):
    misses = [
        (row["ability_id"], row["name"]) for row in fixture_rows
        if row["icon"].startswith(CLASS_FAMILIES)
        and not game_data.is_class_line(game_data.skill_line_for(row["ability_id"], row["icon"]))
    ]
    assert misses == []


def test_renamed_skills_resolve_to_class_lines(game_data):
    for ability_id, name in RENAMED.items():
        entry = game_data.ability(ability_id)
        assert entry is not None and entry["name"] == name, (ability_id, name)
        assert game_data.is_class_line(entry["skill_line"]), (name, entry["skill_line"])


def test_substring_false_positives_are_not_class_lines(game_data):
    assert game_data.skill_line_for(38745) == "Two Handed"      # Carve, not Herald (Fatecarver)
    assert game_data.skill_line_for(85187) == "Dual Wield"      # Rend, not Living Death (Render Flesh)
    assert game_data.skill_line_for(42176) == "Undaunted"       # Bone Surge, not Storm Calling (Surge)


def test_scribed_pseudo_ids_resolve_by_grimoire_icon(game_data, fixture_rows):
    scribed = [row for row in fixture_rows if row["icon"].startswith("ability_grimoire_")]
    assert scribed, "fixture should contain scribed skills"
    for row in scribed:
        line = game_data.skill_line_for(row["ability_id"], row["icon"])
        assert line is not None and not game_data.is_class_line(line), row


def test_analyze_player_pads_from_class(game_data):
    analyzer = ESOSubclassAnalyzer(game_data=game_data)
    bars = [Ability(ability_id=183006, ability_name="Cephaliarch's Flail", ability_icon="ability_arcanist_003_a"),
            Ability(ability_id=38745, ability_name="Carve", ability_icon="ability_2handed_002_a")]
    subclasses, padded = analyzer.analyze_player(bars, "Arcanist")
    assert sorted(subclasses) == ["Curative", "Herald", "Soldier"]
    assert sorted(padded) == ["Curative", "Soldier"]


def test_analyze_player_cross_class_pads_only_the_missing_line(game_data, fixture_rows):
    dawn = next(row for row in fixture_rows
                if game_data.skill_line_for(row["ability_id"], row["icon"]) == "Dawn's Wrath")
    analyzer = ESOSubclassAnalyzer(game_data=game_data)
    bars = [Ability(ability_id=183006, ability_name="Cephaliarch's Flail", ability_icon="ability_arcanist_003_a"),
            Ability(ability_id=dawn["ability_id"], ability_name=dawn["name"], ability_icon=dawn["icon"])]
    subclasses, padded = analyzer.analyze_player(bars, "Arcanist")
    assert "Dawn" in subclasses and "Herald" in subclasses
    assert len(subclasses) == 3 and len(padded) == 1 and padded[0] in ("Curative", "Soldier")


def test_analyze_player_without_evidence_stays_x(game_data):
    # Empty or unreadable bars must not become an invented three-line class build.
    analyzer = ESOSubclassAnalyzer(game_data=game_data)
    bars = [Ability(ability_id=0, ability_name="Empty", ability_icon=""),
            Ability(ability_id=None, ability_name="", ability_icon="")]
    assert analyzer.analyze_player(bars, "Arcanist") == (["x", "x", "x"], [])


def test_analyze_player_weapon_only_bars_pad_from_class(game_data):
    # Real abilities but no class skill: the class is known, so its lines are padded.
    analyzer = ESOSubclassAnalyzer(game_data=game_data)
    subclasses, padded = analyzer.analyze_player(
        [Ability(ability_id=38745, ability_name="Carve", ability_icon="ability_2handed_002_a")], "Dragonknight")
    assert sorted(subclasses) == ["Ardent", "Draconic", "Earthen"] and sorted(padded) == sorted(subclasses)


def test_publish_path_keeps_padded_lines_from_best_player(game_data):
    import asyncio
    from src.eso_build_o_rama.models import TrialReport
    from src.eso_build_o_rama.trial_scanner import TrialScanner

    def player(name, dps, padded):
        return PlayerBuild(character_name=name, class_name="Arcanist", role="dps", dps=dps, report_code=f"r{dps}",
                           subclasses=["Herald", "Curative", "Soldier"], subclasses_padded=padded,
                           sets_equipped={"Deadly Strike": 5, "Ansuul's Torment": 5})

    weak, strong = player("A", 1000, ["Curative", "Soldier"]), player("B", 2000, ["Soldier"])
    report = TrialReport(trial_name="Aetherian Archive", boss_name="The Mage", fight_id=3, report_code="r1",
                         update_version="u51")
    report.common_builds = [
        CommonBuild(build_slug="curative-herald-soldier-x-y", subclasses=weak.subclasses,
                    subclasses_padded=weak.subclasses_padded, best_player=weak, all_players=[weak],
                    trial_name=report.trial_name, boss_name=report.boss_name),
        CommonBuild(build_slug="curative-herald-soldier-x-y", subclasses=strong.subclasses,
                    subclasses_padded=strong.subclasses_padded, best_player=strong, all_players=[strong],
                    trial_name=report.trial_name, boss_name=report.boss_name),
    ]
    scanner = TrialScanner(api_client=object())
    published = asyncio.run(scanner.get_publishable_builds({"Aetherian Archive": [report]}))
    assert len(published) == 1
    assert published[0].best_player.character_name == "B"
    assert published[0].subclasses_padded == ["Soldier"]
    fallback = scanner._create_fallback_build(weak, report)
    assert fallback.subclasses_padded == ["Curative", "Soldier"]


def test_analyze_player_unknown_class_pads_with_x(game_data):
    analyzer = ESOSubclassAnalyzer(game_data=game_data)
    subclasses, padded = analyzer.analyze_player(
        [Ability(ability_id=183006, ability_name="Cephaliarch's Flail", ability_icon="ability_arcanist_003_a")], "")
    assert subclasses == ["Herald", "x", "x"] and padded == []


def test_legacy_name_path_without_game_data():
    analyzer = ESOSubclassAnalyzer(game_data=None, load_game_data=False)
    subclasses, padded = analyzer.analyze_player(
        [Ability(ability_id=0, ability_name="Lava Whip", ability_icon="")], "DragonKnight")
    assert "Ardent" in subclasses and sorted(padded) == ["Draconic", "Earthen"]
    # The old name-list entry point still works for callers that have names only.
    assert "Ardent" in analyzer.analyze_subclasses(["Lava Whip"])


def test_display_parts_mark_padded_lines():
    build = CommonBuild(
        subclasses=["Herald", "Curative", "Soldier"], subclasses_padded=["Curative", "Soldier"],
        best_player=PlayerBuild(class_name="Arcanist"),
    )
    parts = build.get_display_parts(abbreviated=True)
    assert parts == [("Curative", True, True), ("Herald", True, False), ("Soldier", True, True)]


def test_display_parts_fall_back_to_best_player_padding():
    # Consolidation paths construct the build from players; the player's list must count.
    build = CommonBuild(
        subclasses=["Herald", "Curative", "Soldier"],
        best_player=PlayerBuild(class_name="Arcanist", subclasses_padded=["Curative", "Soldier"]),
    )
    assert build.get_padded_subclasses() == ["Curative", "Soldier"]
    assert [p for p in build.get_display_parts(abbreviated=True) if p[2]] == [("Curative", True, True), ("Soldier", True, True)]


def test_data_store_round_trips_padded_lines(tmp_path):
    store = DataStore(builds_file=str(tmp_path / "builds.json"))
    player = PlayerBuild(character_name="A", class_name="Arcanist",
                         subclasses=["Herald", "Curative", "Soldier"], subclasses_padded=["Curative", "Soldier"])
    build = CommonBuild(build_slug="curative-herald-soldier-a-b", subclasses=player.subclasses,
                        subclasses_padded=player.subclasses_padded, best_player=player, all_players=[player])
    data = store._serialize_build(build)
    back = store._deserialize_build(data)
    assert back.subclasses_padded == ["Curative", "Soldier"]
    assert back.best_player.subclasses_padded == ["Curative", "Soldier"]
    # builds.json written before this field existed deserialises to no padding.
    del data["subclasses_padded"]
    del data["best_player"]["subclasses_padded"]
    old = store._deserialize_build(data)
    assert old.subclasses_padded == [] and old.best_player.subclasses_padded == []


def test_esohub_urls_from_game_data(game_data):
    assert game_data.set_esohub_url("Slimecraw") == f"{ESO_HUB_BASE}/en/sets/slimecraw"
    assert game_data.set_esohub_url(set_id=270) == f"{ESO_HUB_BASE}/en/sets/slimecraw"
    assert game_data.set_esohub_url("No Such Set") is None
    assert game_data.mundus_esohub_url("The Warrior") == f"{ESO_HUB_BASE}/en/mundus-stones/the-warrior"


def test_page_generator_link_filters(game_data):
    generator = PageGenerator.__new__(PageGenerator)
    generator.game_data = game_data
    assert generator._eso_hub_mundus_url("The Thief") == f"{ESO_HUB_BASE}/en/mundus-stones/the-thief"
    assert generator._eso_hub_set_url("Perfected Ansuul's Torment").startswith(f"{ESO_HUB_BASE}/en/sets/")
    generator.game_data = None
    assert generator._eso_hub_mundus_url("The Thief") == f"{ESO_HUB_BASE}/en/mundus-stones/the-thief"
    assert generator._eso_hub_set_url("Deadly Strike") == f"{ESO_HUB_BASE}/en/sets/deadly-strike"
    assert generator._eso_hub_mundus_url("") == "#"


# --- complete 2-piece sets: reference cases --------------------------------
#
# GameData.complete_two_piece_sets ports the research oracle (final_rule.py). The
# 30 cases below are the self-tests of the research reference rule (dr_complete.py),
# which treats a piece with an empty item_name as absent even when its set_id is
# known; the oracle and the helper count it. All 30 give the same result under both
# rules, so test_empty_item_name_with_a_known_set_id_is_present tells them apart.


def G(slot, name, sid, sname):
    return {"slot": slot, "item_name": name, "set_id": sid, "set_name": sname}


EMPTY = {"item_name": "", "set_id": 0, "set_name": ""}
ARMOUR = ("head", "chest", "shoulders", "belt", "hands", "legs", "feet")


def _reference_cases():
    """dr_complete.py's selftest() cases, copied verbatim: (label, gear as stored in
    builds.json, {set_id: (complete on the front bar, on the back bar)})."""
    MC, MCP = 369, 522            # Merciless Charge / Perfected
    SC, SCP = 413, 425            # Spectral Cloak (DW) / Perfected
    PR, PRP = 314, 529            # Puncturing Remedy (1H+shield) / Perfected
    CW, CWP = 373, 526            # Crushing Wall / Perfected
    GR, GRP = 318, 533            # Grand Rejuvenation / Perfected
    SOB, NAZ, SLIME = 436, 633, 270
    HUNTS = 845                   # Huntsman's Warmask (mythic, head)
    ORPH, MYL, CHG = 801, 877, 711  # monster-style sets typed Dungeon / None / PVP
    BROKEN = 381                  # Broken Soul (2 rings)
    TB, TBP = 368, 362            # Timeless Blessing (Asylum resto) / Perfected
    cases = [
        ("1 monster head+shoulders", [G("head", "Symphony of Blades Mask", SOB, "Symphony of Blades"),
                                      G("shoulders", "Symphony of Blades Arm Cops", SOB, "Symphony of Blades")],
         {"436": (True, True)}),
        ("2 monster head only", [G("head", "Nazaray Mask", NAZ, "Nazaray")], {}),
        ("3 monster head + different monster shoulders", [G("head", "Nazaray Mask", NAZ, "Nazaray"),
                                                          G("shoulders", "Slimecraw Arm Cops", SLIME, "Slimecraw")], {}),
        ("4 mythic head + monster shoulders", [G("head", "Huntsman's Warmask", HUNTS, "Huntsman's Warmask"),
                                               G("shoulders", "Slimecraw Arm Cops", SLIME, "Slimecraw")], {}),
        ("5 2H greatsword back bar", [G("backup_main_hand", "The Maelstrom's Perfected Greatsword", MCP, "Perfected Merciless Charge"),
                                      dict(EMPTY, slot="backup_off_hand")], {"369": (False, True)}),
        ("6 2H Battle Axe back bar (legacy keyword miss)", [G("backup_main_hand", "The Maelstrom's Perfected Battle Axe", MCP, "Perfected Merciless Charge"),
                                                            dict(EMPTY, slot="backup_off_hand")], {"369": (False, True)}),
        ("7 2H Maul front bar", [G("main_hand", "The Maelstrom's Maul", MC, "Merciless Charge"),
                                 dict(EMPTY, slot="off_hand")], {"369": (True, False)}),
        ("8 staff front + same staff back", [G("main_hand", "The Maelstrom's Perfected Inferno Staff", CWP, "Perfected Crushing Wall"),
                                             dict(EMPTY, slot="off_hand"),
                                             G("backup_main_hand", "The Maelstrom's Inferno Staff", CW, "Crushing Wall"),
                                             dict(EMPTY, slot="backup_off_hand")], {"373": (True, True)}),
        ("9 DW pair same bar", [G("main_hand", "Blackrose Perfected Dagger", SCP, "Perfected Spectral Cloak"),
                                G("off_hand", "Blackrose Perfected Dagger", SCP, "Perfected Spectral Cloak")], {"413": (True, False)}),
        ("10 DW pair perfected + normal same bar", [G("main_hand", "Blackrose Perfected Dagger", SCP, "Perfected Spectral Cloak"),
                                                    G("off_hand", "Blackrose Dagger", SC, "Spectral Cloak")], {"413": (True, False)}),
        ("11 one arena 1H per bar (split)", [G("main_hand", "Blackrose Perfected Dagger", SCP, "Perfected Spectral Cloak"),
                                             G("off_hand", "Z'en's Dagger", 455, "Z'en's Redress"),
                                             G("backup_main_hand", "Blackrose Perfected Dagger", SCP, "Perfected Spectral Cloak"),
                                             G("backup_off_hand", "Z'en's Dagger", 455, "Z'en's Redress")], {}),
        ("12 1H + shield same set", [G("main_hand", "The Master's Perfected Sword", PRP, "Perfected Puncturing Remedy"),
                                     G("off_hand", "The Master's Perfected Shield", PRP, "Perfected Puncturing Remedy")], {"314": (True, False)}),
        ("13 lone 1H, empty off-hand", [G("main_hand", "Blackrose Perfected Dagger", SCP, "Perfected Spectral Cloak"),
                                        dict(EMPTY, slot="off_hand")], {}),
        ("14 resto front (Grand Rejuvenation) + 2H back (Merciless)", [
            G("main_hand", "The Master's Perfected Restoration Staff", GRP, "Perfected Grand Rejuvenation"), dict(EMPTY, slot="off_hand"),
            G("backup_main_hand", "The Maelstrom's Greatsword", MC, "Merciless Charge"), dict(EMPTY, slot="backup_off_hand")],
         {"318": (True, False), "369": (False, True)}),
        ("15 monster-style set typed Dungeon", [G("head", "Orpheon Mask", ORPH, "Orpheon the Tactician"),
                                                G("shoulders", "Orpheon Arm Cops", ORPH, "Orpheon the Tactician")], {"801": (True, True)}),
        ("16 monster-style set typed None", [G("head", "Mylenne Mask", MYL, "Mylenne Moon-Caller"),
                                             G("shoulders", "Mylenne Arm Cops", MYL, "Mylenne Moon-Caller")], {"877": (True, True)}),
        ("17 Cyrodiil monster-style typed PVP", [G("head", "General Helm", CHG, "Colovian Highlands General"),
                                                 G("shoulders", "General Pauldron", CHG, "Colovian Highlands General")], {"711": (True, True)}),
        ("18 Broken Soul two rings", [G("ring1", "Broken Soul Ring", BROKEN, "Broken Soul"),
                                      G("ring2", "Broken Soul Ring", BROKEN, "Broken Soul")], {"381": (True, True)}),
        ("19 Asylum resto front bar (Trial 2pc)", [G("main_hand", "The Asylum's Perfected Restoration Staff", TBP, "Perfected Timeless Blessing"),
                                                   dict(EMPTY, slot="off_hand")], {"368": (True, False)}),
        ("20 name-only identity (set_id missing)", [G("backup_main_hand", "The Maelstrom's Perfected Greatsword", None, "Perfected Merciless Charge"),
                                                    dict(EMPTY, slot="backup_off_hand")], {"369": (False, True)}),
        ("21 unknown noun, empty off-hand -> assume 2H", [G("main_hand", "Mystery Weapon of Maelstrom", MC, "Merciless Charge"),
                                                          dict(EMPTY, slot="off_hand")], {"369": (True, False)}),
        ("22 5pc body set never 'complete 2pc'", [G(s, "Null Arca X", 772, "Perfected Slivers of the Null Arca") for s in ARMOUR[:5]], {}),
        ("23 poison slot ignored", [G("slot_14", "Drain Magicka Poison", 0, ""), G("head", "Slimecraw Mask", SLIME, "Slimecraw")], {}),
        ("24 Oakensoul: back-bar 2H never active", [G("ring2", "Oakensoul Ring", 658, "Oakensoul Ring"),
                                                    G("backup_main_hand", "The Maelstrom's Greatsword", MC, "Merciless Charge"),
                                                    dict(EMPTY, slot="backup_off_hand")], {}),
        ("25 Oakensoul: monster head+shoulders still complete (front only)", [
            G("ring2", "Oakensoul Ring", 658, "Oakensoul Ring"),
            G("head", "Nazaray Mask", NAZ, "Nazaray"), G("shoulders", "Nazaray Arm Cops", NAZ, "Nazaray")], {"633": (True, False)}),
        ("26 2H noun with non-empty off-hand (impossible) -> 1 piece", [
            G("main_hand", "The Maelstrom's Greatsword", MC, "Merciless Charge"),
            G("off_hand", "Z'en's Dagger", 455, "Z'en's Redress")], {}),
        ("27 shield from 1H&S set, 1H from another set", [
            G("main_hand", "Sword of Something", 455, "Z'en's Redress"),
            G("off_hand", "The Master's Perfected Shield", PRP, "Perfected Puncturing Remedy")], {}),
        ("28 1H&S set worn as two 1H (DW) still counts 2", [
            G("main_hand", "The Master's Perfected Sword", PRP, "Perfected Puncturing Remedy"),
            G("off_hand", "The Master's Perfected Dagger", PRP, "Perfected Puncturing Remedy")], {"314": (True, False)}),
        ("29 empty head slot + monster shoulders", [dict(EMPTY, slot="head"),
                                                    G("shoulders", "Nazaray Arm Cops", NAZ, "Nazaray")], {}),
        ("30 bow front (Virulent Shot) + 2H back (Merciless)", [
            G("main_hand", "Blackrose Perfected Bow", 426, "Perfected Virulent Shot"), dict(EMPTY, slot="off_hand"),
            G("backup_main_hand", "The Maelstrom's Perfected Greatsword", MCP, "Perfected Merciless Charge"),
            dict(EMPTY, slot="backup_off_hand")], {"414": (True, False), "369": (False, True)}),
    ]
    return cases


REFERENCE_CASES = _reference_cases()

# The oracle's (kind, family) for each set the reference cases complete.
REFERENCE_KINDS = {
    "436": ("Monster", "monster"), "633": ("Monster", "monster"), "711": ("Monster", "monster"),
    "801": ("Monster", "monster"), "877": ("Monster", "monster"),
    "314": ("Arena", "weapon"), "318": ("Arena", "weapon"), "368": ("Arena", "weapon"),
    "369": ("Arena", "weapon"), "373": ("Arena", "weapon"), "413": ("Arena", "weapon"),
    "414": ("Arena", "weapon"),
    "381": ("2-piece", "jewellery"),
}


def _complete(game_data, gear):
    """{set_id: (front, back)} for the complete 2-piece sets of *gear*."""
    return {s["set_id"]: s["bars"] for s in game_data.complete_two_piece_sets(gear)}


def _merciless(bars):
    return {"set_id": "369", "name": "Merciless Charge", "kind": "Arena", "family": "weapon", "bars": bars}


@pytest.mark.parametrize("label, gear, expected", REFERENCE_CASES, ids=[case[0] for case in REFERENCE_CASES])
def test_reference_cases(game_data, label, gear, expected):
    found = game_data.complete_two_piece_sets(gear)
    assert {s["set_id"]: s["bars"] for s in found} == expected
    for s in found:
        assert (s["kind"], s["family"]) == REFERENCE_KINDS[s["set_id"]], s
        assert s["name"] == game_data.sets[s["set_id"]]["name"]


def test_gear_pieces_and_other_mappings_count_like_stored_gear_dicts(game_data):
    # The oracle reads a piece with .get, so any mapping works there; so it must here.
    for label, gear, _ in REFERENCE_CASES:
        expected = game_data.complete_two_piece_sets(gear)
        pieces = [GearPiece(slot=g["slot"], item_name=g["item_name"], set_id=g["set_id"], set_name=g["set_name"])
                  for g in gear]
        assert game_data.complete_two_piece_sets(pieces) == expected, label
        for mapping in (types.MappingProxyType, collections.UserDict):
            assert game_data.complete_two_piece_sets([mapping(g) for g in gear]) == expected, (label, mapping)


class _FourFields:
    """A gear piece that fails the test when anything but its four fields is read."""

    def __init__(self, slot, item_name, set_id, set_name):
        self.slot, self.item_name, self.set_id, self.set_name = slot, item_name, set_id, set_name

    def __getattr__(self, name):
        raise AssertionError(f"complete_two_piece_sets read {name!r}")


def test_reads_only_slot_names_and_set_id_changes_nothing_and_logs_nothing(game_data, caplog):
    # Never the piece's bar (it says 1 for body pieces), and never the player's
    # sets_equipped or sets_bar1/2: the helper is given gear only.
    caplog.set_level(logging.DEBUG)
    for label, gear, expected in REFERENCE_CASES:
        before = copy.deepcopy(gear)
        assert _complete(game_data, [_FourFields(**g) for g in gear]) == expected, label
        game_data.complete_two_piece_sets(gear)
        assert gear == before, label
    assert caplog.records == []


# --- complete 2-piece sets: the rule's other cases -------------------------


def test_oakensoul_set_id_is_the_oakensoul_ring(game_data):
    assert game_data.sets[str(OAKENSOUL_SET_ID)]["name"] == "Oakensoul Ring"


@pytest.mark.parametrize("name, off_hand_present, expected", [
    ("The Maelstrom's Perfected Battle Axe", False, True),   # 'Battle Axe' is tried before 'Axe'
    ("The Maelstrom's Maul", False, True),
    ("Blackrose Perfected Bow", False, True),
    ("the asylum's perfected RESTORATION STAFF", False, True),
    ("The Maelstrom's Greatsword", True, False),              # an off hand on the bar wins
    ("Axe of the Bear", False, False),                        # one-handed nouns
    ("Elbow Dagger", False, False),                           # whole words: no 'Bow' in 'Elbow'
    ("The Master's Perfected Shield", False, False),
    ("Mystery Weapon of Maelstrom", False, True),             # no noun, no off hand
    ("Mystery Weapon of Maelstrom", True, False),
    (None, False, True),
])
def test_is_two_handed(name, off_hand_present, expected):
    assert is_two_handed(name, off_hand_present) is expected


def test_two_hander_with_an_off_hand_of_another_set_completes_neither(game_data):
    gear = [G("main_hand", "The Maelstrom's Greatsword", 369, "Merciless Charge"),
            G("off_hand", "Blackrose Dagger", 413, "Spectral Cloak")]
    assert _complete(game_data, gear) == {}
    # By the same rule (each counts 1) an off hand of the same set completes it.
    gear[1] = G("off_hand", "The Maelstrom's Dagger", 369, "Merciless Charge")
    assert _complete(game_data, gear) == {"369": (True, False)}


def test_battle_axe_and_maul_count_two_with_no_off_hand(game_data):
    # The legacy two-hander keywords ('battleaxe', 'warhammer') miss both nouns.
    back = [G("backup_main_hand", "The Maelstrom's Perfected Battle Axe", 522, "Perfected Merciless Charge")]
    front = [G("main_hand", "The Maelstrom's Maul", 369, "Merciless Charge")]
    assert game_data.complete_two_piece_sets(back) == [_merciless((False, True))]
    assert game_data.complete_two_piece_sets(front) == [_merciless((True, False))]


def test_tarcyr_head_and_shoulders_are_monster_though_typed_none(game_data):
    assert game_data.sets["876"]["type"] is None
    gear = [G("head", "Tarcyr Mask", 876, "Tarcyr"), G("shoulders", "Tarcyr Pauldrons", 876, "Tarcyr")]
    assert game_data.complete_two_piece_sets(gear) == [
        {"set_id": "876", "name": "Tarcyr", "kind": "Monster", "family": "monster", "bars": (True, True)}]


def test_timeless_blessing_staff_is_arena(game_data):
    # The table types the Asylum weapon sets 'Trial'; the owner counts them as arena
    # weapons (2026-12-09).
    assert game_data.sets["368"]["type"] == "Trial"
    gear = [G("main_hand", "The Asylum's Restoration Staff", 368, "Timeless Blessing")]
    assert game_data.complete_two_piece_sets(gear) == [
        {"set_id": "368", "name": "Timeless Blessing", "kind": "Arena", "family": "weapon", "bars": (True, False)}]


def test_mythic_head_single_monster_piece_and_five_piece_sets_give_nothing(game_data):
    def piece(slot, name, set_id, set_name):
        return GearPiece(slot=slot, item_name=name, set_id=set_id, set_name=set_name)

    head_and_shoulders = [piece("head", "Huntsman's Warmask", 845, "Huntsman's Warmask"),
                          piece("shoulders", "Slimecraw Arm Cops", 270, "Slimecraw")]
    assert game_data.complete_two_piece_sets(head_and_shoulders) == []
    assert game_data.complete_two_piece_sets(head_and_shoulders[1:]) == []
    kit = [piece(slot, "Deadly Strike X", 127, "Deadly Strike") for slot in ("chest", "belt", "hands", "legs", "feet")]
    kit += [piece(slot, "Null Arca X", 772, "Perfected Slivers of the Null Arca")
            for slot in ("neck", "ring1", "ring2", "main_hand", "backup_main_hand")]
    assert game_data.complete_two_piece_sets(kit) == []
    kit += [piece("head", "Slimecraw Mask", 270, "Slimecraw"), piece("shoulders", "Slimecraw Arm Cops", 270, "Slimecraw")]
    assert _complete(game_data, kit) == {"270": (True, True)}


@pytest.mark.parametrize("slot", ["slot_14", "slot_15", "costume", ""])
def test_slots_outside_body_and_weapons_are_ignored(game_data, slot):
    gear = [G(slot, "Slimecraw Arm Cops", 270, "Slimecraw"), G("head", "Slimecraw Mask", 270, "Slimecraw")]
    assert _complete(game_data, gear) == {}


def test_perfected_and_normal_pieces_fold_into_the_unperfected_set(game_data):
    pair = [G("main_hand", "Blackrose Perfected Dagger", 425, "Perfected Spectral Cloak"),
            G("off_hand", "Blackrose Dagger", 413, "Spectral Cloak")]
    spectral = {"set_id": "413", "name": "Spectral Cloak", "kind": "Arena", "family": "weapon", "bars": (True, False)}
    assert game_data.complete_two_piece_sets(pair) == [spectral]
    assert game_data.complete_two_piece_sets([pair[0], dict(pair[0], slot="off_hand")]) == [spectral]


def test_a_perfected_set_without_its_unperfected_entry_keeps_its_own_id_and_name(game_data):
    # As in the oracle. The u51 table has the unperfected entry of every perfected set.
    assert [set_id for set_id, entry in game_data.sets.items()
            if (entry.get("name") or "").lower().startswith("perfected ")
            and str(entry.get("unperfected_id")) not in game_data.sets] == []
    sets = {"10": {"name": "Perfected Foo", "type": "Arena", "max_equip": 2, "unperfected_id": 11}}
    data = GameData(update="test", abilities={}, skill_lines={}, mundus={}, sets=sets)
    assert data.complete_two_piece_sets([G("main_hand", "Foo Greatsword", 10, "Perfected Foo")]) == [
        {"set_id": "10", "name": "Perfected Foo", "kind": "Arena", "family": "weapon", "bars": (True, False)}]


def test_empty_item_name_with_a_known_set_id_is_present(game_data):
    # Stored Huntsman's Warmask heads have an empty item_name. dr_complete's rule
    # drops such a piece: under it the first two asserts would give {} and
    # {"369": (True, False)}.
    gear = [G("head", "", 270, "Slimecraw"), G("shoulders", "Slimecraw Arm Cops", 270, "Slimecraw")]
    assert _complete(game_data, gear) == {"270": (True, True)}
    # An off hand known only by its set id is present, so the two-hander beside it counts 1.
    gear = [G("main_hand", "The Maelstrom's Greatsword", 369, "Merciless Charge"), G("off_hand", "", 413, "Spectral Cloak")]
    assert _complete(game_data, gear) == {}
    # So is an Oakensoul Ring: the back bar is not live.
    gear = [G("ring1", "", 658, "Oakensoul Ring"), G("backup_main_hand", "The Maelstrom's Greatsword", 369, "Merciless Charge")]
    assert _complete(game_data, gear) == {}
    # With no item_name and no known set id a piece is absent, whatever its set_name.
    gear = [G("head", "", 0, "Slimecraw"), G("shoulders", "Slimecraw Arm Cops", 270, "Slimecraw")]
    assert _complete(game_data, gear) == {}


@pytest.mark.parametrize("set_id", [0, "0", None, "", 999999])
def test_a_piece_without_a_known_set_id_is_found_by_name(game_data, set_id):
    gear = [G("main_hand", "The Maelstrom's Perfected Greatsword", set_id, "Perfected Merciless Charge")]
    assert _complete(game_data, gear) == {"369": (True, False)}
    # Without 'Perfected ' when only the plain name is in the table, in any case.
    gear = [G("head", "Slimecraw Mask", set_id, "Perfected Slimecraw"),
            G("shoulders", "Slimecraw Arm Cops", set_id, " SLIMECRAW ")]
    assert _complete(game_data, gear) == {"270": (True, True)}
    assert _complete(game_data, [G("head", "A", set_id, "No Such Set"), G("shoulders", "B", set_id, "No Such Set")]) == {}


def test_none_names_read_as_empty(game_data):
    assert game_data.complete_two_piece_sets(
        [GearPiece(slot="main_hand", item_name=None, set_id=None, set_name=None), GearPiece(slot="")]) == []
    # No weapon noun and no off hand: the main hand counts 2.
    lone = [GearPiece(slot="main_hand", item_name=None, set_id=369, set_name=None)]
    assert game_data.complete_two_piece_sets(lone) == [_merciless((True, False))]
    assert game_data.complete_two_piece_sets(None) == [] and game_data.complete_two_piece_sets([]) == []


def test_sorted_monster_arena_two_piece_then_by_name(game_data):
    gear = [G("ring1", "Broken Soul Ring", 381, "Broken Soul"), G("ring2", "Broken Soul Ring", 381, "Broken Soul"),
            G("backup_main_hand", "The Maelstrom's Greatsword", 369, "Merciless Charge"),
            G("main_hand", "The Master's Restoration Staff", 318, "Grand Rejuvenation"),
            G("head", "Symphony of Blades Mask", 436, "Symphony of Blades"),
            G("shoulders", "Symphony of Blades Arm Cops", 436, "Symphony of Blades")]
    assert [(s["kind"], s["name"]) for s in game_data.complete_two_piece_sets(gear)] == [
        ("Monster", "Symphony of Blades"), ("Arena", "Grand Rejuvenation"), ("Arena", "Merciless Charge"),
        ("2-piece", "Broken Soul")]


def test_family_comes_from_the_slots_worn_and_kind_from_family_and_type():
    sets = {"1": {"name": "Pair", "type": "Monster", "max_equip": 2},
            "2": {"name": "Duel", "type": "PVP", "max_equip": 2}}
    data = GameData(update="test", abilities={}, skill_lines={}, mundus={}, sets=sets)

    def kinds(gear):
        return [(s["family"], s["kind"]) for s in data.complete_two_piece_sets(gear)]

    assert kinds([G("head", "A", 1, "Pair"), G("ring1", "B", 1, "Pair")]) == [("mixed", "2-piece")]
    assert kinds([G("neck", "A", 1, "Pair"), G("ring2", "B", 1, "Pair")]) == [("jewellery", "2-piece")]
    assert kinds([G("main_hand", "Duel Sword", 2, "Duel"), G("off_hand", "Duel Shield", 2, "Duel")]) == [("weapon", "2-piece")]


# --- complete 2-piece sets on the tracked data, and identity guards ---------


def _stored_builds_files():
    """The u51 sample fixture and the builds.json of every update that
    data/update_config.json marks archived (a newly archived update joins here,
    and fails the pins below until its own are added)."""
    updates = json.loads((ROOT / "data" / "update_config.json").read_text(encoding="utf-8")).get("updates", {})
    archived = sorted(info.get("path_prefix") or key for key, info in updates.items() if info.get("status") == "archived")
    return {"fixture": ROOT / "tests" / "fixtures" / "u51_sample_builds.json",
            **{prefix: ROOT / "output" / prefix / "builds.json" for prefix in archived}}


STORED_BUILDS = _stored_builds_files()

# Measured with the research oracle (final_rule.py) on the u51 bundle, 2026-12-09:
# complete sets per stored entry (0/1/2/3 or more), weapon-family sets by bars
# (back/front/both), and Battle Axe/Maul main hands of a 2-piece set with no off
# hand. Rewriting a tracked builds.json moves its pins (u49's moved with its
# partition-28 rescan, 3or.7).
RECONCILIATION = {
    "fixture": dict(per_entry=(3, 16, 2, 0), weapon_back_front_both=(16, 1, 0), axe_maul=0),
    "u48": dict(per_entry=(86, 2480, 301, 58), weapon_back_front_both=(2394, 195, 0), axe_maul=7),
    "u49": dict(per_entry=(102, 2342, 247, 42), weapon_back_front_both=(2086, 222, 0), axe_maul=11),
    "u50": dict(per_entry=(100, 2345, 323, 0), weapon_back_front_both=(2254, 247, 0), axe_maul=10),
}
AXE_OR_MAUL = re.compile(r"\b(battle axe|maul)\b", re.IGNORECASE)
PLACEMENT = {(False, True): "back", (True, False): "front", (True, True): "both"}


@pytest.fixture(scope="module")
def stored_builds():
    cache = {}

    def load(dataset):
        if dataset not in cache:
            path = STORED_BUILDS[dataset]
            # DataStore reads a missing file as no builds, which would pass every guard.
            assert path.is_file(), f"{path} is tracked in git and should be present"
            cache[dataset] = DataStore(builds_file=str(path)).get_all_builds()
            assert cache[dataset], f"{path} holds no builds"
        return cache[dataset]

    return load


def _axe_maul_main_hands(game_data, player):
    """(bar, set id) of each Battle Axe or Maul main hand of a 2-piece set with no off
    hand on its bar: two-handers the legacy keywords do not recognise."""
    pieces = {piece.slot: piece for piece in player.gear}
    found = []
    for bar, (main_slot, off_slot) in WEAPON_BARS.items():
        main, off = pieces.get(main_slot), pieces.get(off_slot)
        if main is None or not AXE_OR_MAUL.search(main.item_name or ""):
            continue
        if off is not None and ((off.item_name or "").strip() or str(off.set_id) in game_data.sets):
            continue
        entry = game_data.sets.get(str(main.set_id))
        set_id = str(entry.get("unperfected_id") or main.set_id) if entry else None
        if set_id and game_data.sets.get(set_id, {}).get("max_equip") == 2:
            found.append((bar, set_id))
    return found


@pytest.mark.parametrize("dataset", sorted(STORED_BUILDS))
def test_complete_two_piece_sets_on_stored_data(game_data, stored_builds, dataset):
    per_entry, placement = [0, 0, 0, 0], collections.Counter()
    axe_maul, not_complete = 0, []
    for build in stored_builds(dataset):
        for player in build.all_players:
            found = game_data.complete_two_piece_sets(player.gear)
            per_entry[min(len(found), 3)] += 1
            placement.update(PLACEMENT[s["bars"]] for s in found if s["family"] == "weapon")
            bars = {s["set_id"]: s["bars"] for s in found}
            for bar, set_id in _axe_maul_main_hands(game_data, player):
                axe_maul += 1
                if not bars.get(set_id, (False, False))[bar - 1]:
                    not_complete.append(f"{build.trial_name} / {build.boss_name}: {player.character_name} bar {bar}")
    measured = dict(per_entry=tuple(per_entry), axe_maul=axe_maul,
                    weapon_back_front_both=(placement["back"], placement["front"], placement["both"]))
    assert not not_complete, "Battle Axe/Maul not complete on its bar:\n" + "\n".join(not_complete)
    assert dataset in RECONCILIATION, f"no pins for {dataset} (docs/UPDATE_FLIP.md step 2); measured {measured}"
    assert measured == RECONCILIATION[dataset]


@pytest.fixture(scope="module")
def max_equip_of(game_data):
    """max_equip of a set by name (exact, or without 'Perfected '), from every imported
    bundle, newest first; 'unknown' when none knows the name. The identity guards hold
    no pins, so unlike the reconciliation they read every bundle: an archive frozen
    after u51 names sets the u51 table lacks, and an older archive keeps the old name
    of a set renamed since."""
    by_name = {}
    for update in reversed(GameData.available_updates()):
        bundle = GameData.load(update)
        for entry in (bundle.sets if bundle else {}).values():
            by_name.setdefault((entry.get("name") or "").strip().lower(), entry)

    def max_equip(name):
        key = name.strip().lower()
        entry = by_name.get(key) or by_name.get(key.removeprefix("perfected "))
        return entry.get("max_equip") if entry else "unknown"

    return max_equip


@pytest.mark.parametrize("dataset", sorted(STORED_BUILDS))
def test_no_stored_signature_names_a_two_piece_set(max_equip_of, stored_builds, dataset):
    """Identity guard (a): no stored signature set (CommonBuild.sets), and no stored
    sets_equipped count of 4 or more (the only way into a slug), names a set with
    max_equip 2 (by exact name or without 'Perfected '). Not max_equip < 5: that would
    also catch a legitimate signature of the 4-piece Armor of the Code, or of a 3-piece
    set worn on both bars. Every name judged must resolve, or the guard would pass
    blind: a name no imported bundle knows fails too (import that update's bundle)."""
    problems, entries = [], 0
    for build in stored_builds(dataset):
        where = f"{build.trial_name} / {build.boss_name} {build.build_slug}"
        problems += [f"{where}: signature set {name!r} (max_equip {max_equip_of(name)})"
                     for name in build.sets if max_equip_of(name) in (2, "unknown")]
        for player in build.all_players:
            entries += 1
            if not player.sets_equipped:
                problems.append(f"{where}: {player.character_name} has no sets_equipped")
            problems += [f"{where}: {player.character_name} has {count} of {name!r} (max_equip {max_equip_of(name)})"
                         for name, count in player.sets_equipped.items()
                         if count >= 4 and max_equip_of(name) in (2, "unknown")]
    assert entries
    assert not problems, "\n".join(problems[:20])


@pytest.fixture(scope="module")
def build_analyzer():
    return BuildAnalyzer()


@pytest.mark.parametrize("dataset", sorted(STORED_BUILDS))
def test_stored_slugs_recompute_from_stored_gear(build_analyzer, stored_builds, max_equip_of, dataset):
    """Identity guard (c): counting each stored player's sets again from their gear
    (the scan-time step) and building the slug gives the build's stored build_slug,
    and the player's scan-time signature sets (BuildAnalyzer.signature_sets, where a
    new build's CommonBuild.sets come from) name no set with max_equip 2. Fails when a
    change to the set count, to PlayerBuild.get_build_slug or to signature_sets would
    move any stored slug or put a 2-piece set in a signature. The guards (a) and (b)
    read stored sets and slugs, so only this one runs both steps that name every live
    page. It compares slugs and signature set names only: a fix that changes
    sets_equipped but neither passes."""
    problems, entries = [], 0
    for build in stored_builds(dataset):
        for player in build.all_players:
            entries += 1
            recounted = copy.deepcopy(player)
            build_analyzer._analyze_gear_sets(recounted)
            where = f"{build.trial_name} / {build.boss_name}: {player.character_name}"
            if recounted.get_build_slug() != build.build_slug:
                problems.append(f"{where} gives {recounted.get_build_slug()!r}, stored {build.build_slug!r}")
            problems += [f"{where} has signature set {name!r} (max_equip {max_equip_of(name)})"
                         for name in BuildAnalyzer.signature_sets(recounted)
                         if max_equip_of(name) in (2, "unknown")]
    assert entries
    assert not problems, "\n".join(problems[:20])


# Identity guard (d) runs synthetic players through the scan. Sets are (set id, name);
# arena weapons (set id, name, item name), each a two-hander.
MERCILESS_CHARGE = (369, "Merciless Charge", "The Maelstrom's Greatsword")
CRUSHING_WALL = (373, "Crushing Wall", "The Maelstrom's Inferno Staff")
GRAND_REJUVENATION = (318, "Grand Rejuvenation", "The Master's Restoration Staff")
TIMELESS_BLESSING = (368, "Timeless Blessing", "The Asylum's Restoration Staff")
SLIMECRAW, NAZARAY, SYMPHONY = (270, "Slimecraw"), (633, "Nazaray"), (436, "Symphony of Blades")
OZEZAN, BARON_ZAUDRUS = (687, "Ozezan the Inferno"), (578, "Baron Zaudrus")


def _scan_player(name, role, five_piece_sets, monster, arena, metric):
    """A player as the scan holds them before BuildAnalyzer counts their sets: three
    class lines, a mundus and masteries (so no buff query) and *metric* for the role.
    The gear is two 5-piece sets (five body pieces; the jewellery and two daggers on
    the front bar) plus two complete 2-piece sets: *monster* on head and shoulders and
    the *arena* two-hander on the back bar."""
    (body_id, body), (jewel_id, jewel) = five_piece_sets
    worn = [(slot, f"{body} {slot.title()}", body_id, body) for slot in ("chest", "belt", "hands", "legs", "feet")]
    worn += [(slot, f"{jewel} {noun}", jewel_id, jewel) for slot, noun in (
        ("neck", "Necklace"), ("ring1", "Ring"), ("ring2", "Ring"), ("main_hand", "Dagger"), ("off_hand", "Dagger"))]
    worn += [(slot, f"{monster[1]} {noun}", *monster) for slot, noun in (("head", "Mask"), ("shoulders", "Pauldrons"))]
    gear = [GearPiece(slot=slot, item_name=item, set_id=set_id, set_name=set_name)
            for slot, item, set_id, set_name in worn]
    gear.append(GearPiece(slot="backup_main_hand", item_name=arena[2], set_id=arena[0], set_name=arena[1], bar=2))
    stats = {"dps": 5_000.0, {"healer": "healing", "tank": "crowd_control"}.get(role, "dps"): metric}
    return PlayerBuild(player_name=f"@{name}", character_name=name, class_name="Arcanist", role=role,
                       subclasses=["Curative", "Herald", "Soldier"], gear=gear, mundus="The Thief",
                       class_masteries=[], **stats)


def test_players_differing_only_in_two_piece_sets_are_one_build_at_scan_time(game_data):
    """Identity guard (d): players whose gear differs only in its complete 2-piece sets
    are one build at scan time, in every role. They get one slug; the consolidation
    across reports on (trial, boss, slug) makes one build of all of them; and that
    build passes its role's threshold with exactly the threshold's number of players
    (5 DPS, 2 healers, 2 tanks), so a split, or a threshold that counted 2-piece sets,
    drops it. The second DPS build, whose players all wear the same 2-piece sets,
    keeps the DPS fallback (publish the most common builds when none reaches 5) from
    hiding such a threshold. The other guards never run this part of the scan: (a)
    and (b) read stored builds, and (c) stops at the slug."""
    import asyncio
    from src.eso_build_o_rama.models import TrialReport
    from src.eso_build_o_rama.trial_scanner import TrialScanner

    dps_sets = ((127, "Deadly Strike"), (702, "Ansuul's Torment"))
    variants = [_scan_player(f"Variant{i}", "dps", dps_sets, monster, arena, 90_000.0 - i)
                for i, (monster, arena) in enumerate([
                    (SLIMECRAW, MERCILESS_CHARGE), (SLIMECRAW, CRUSHING_WALL), (NAZARAY, MERCILESS_CHARGE),
                    (NAZARAY, CRUSHING_WALL), (SYMPHONY, MERCILESS_CHARGE)])]
    alike = [_scan_player(f"Alike{i}", "dps", ((585, "Saxhleel Champion"), (180, "Powerful Assault")),
                          SLIMECRAW, MERCILESS_CHARGE, 80_000.0 - i) for i in range(5)]
    healer_sets = ((185, "Spell Power Cure"), (346, "Jorvuld's Guidance"))
    healers = [_scan_player("Healer0", "healer", healer_sets, SYMPHONY, GRAND_REJUVENATION, 40_000.0),
               _scan_player("Healer1", "healer", healer_sets, OZEZAN, TIMELESS_BLESSING, 39_000.0)]
    tank_sets = ((648, "Pearlescent Ward"), (768, "Lucent Echoes"))
    tanks = [_scan_player("Tank0", "tank", tank_sets, BARON_ZAUDRUS, CRUSHING_WALL, 60.0),
             _scan_player("Tank1", "tank", tank_sets, NAZARAY, MERCILESS_CHARGE, 50.0)]
    for players in (variants, healers, tanks):
        # The premise: within each of these builds, everyone wears other 2-piece sets.
        worn = [frozenset(s["set_id"] for s in game_data.complete_two_piece_sets(p.gear)) for p in players]
        assert all(len(sets) == 2 for sets in worn) and len(set(worn)) == len(players), worn

    analyzer, reports = BuildAnalyzer(), []
    for code, players in (("R1", variants[:2] + alike[:2] + healers[:1] + tanks[:1]),
                          ("R2", variants[2:3] + alike[2:4] + healers[1:] + tanks[1:]),
                          ("R3", variants[3:] + alike[4:])):
        for player in players:
            player.report_code = code
        reports.append(analyzer.analyze_trial_report(TrialReport(
            trial_name="Rockgrove", boss_name="Oaxiltso", fight_id=1, report_code=code, update_version="u51",
            all_players=players)))
    builds = (variants, alike, healers, tanks)
    slugs = [{p.get_build_slug() for p in players} for players in builds]
    assert all(len(slug) == 1 for slug in slugs), slugs

    published = asyncio.run(TrialScanner(api_client=object()).get_publishable_builds({"Rockgrove": reports}))
    assert sorted((b.best_player.role, b.build_slug, b.count) for b in published) == sorted(
        (players[0].role, players[0].get_build_slug(), len(players)) for players in builds)
