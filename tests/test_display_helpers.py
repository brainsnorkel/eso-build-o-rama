"""
Display helpers for the UI refresh (beads eso-build-o-rama-nww.2).

Covers the Python side of the shared template interface:
PlayerBuild.display_handle, CommonBuild.get_class_summary, GameData.mythic_name,
and the Jinja filters mythic_set, mythic_share, two_piece_share, slot_label,
boss_anchor and build_href registered by PageGenerator.
"""

import contextlib
import copy
import json
import logging
import sys
from pathlib import Path
from unittest import mock

import pytest
from jinja2 import Environment

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.eso_build_o_rama.data_store import DataStore  # noqa: E402
from src.eso_build_o_rama.game_data import GameData  # noqa: E402
from src.eso_build_o_rama.models import (  # noqa: E402
    CLASS_LINE_ORDER,
    CLASS_SKILL_LINES,
    SUBCLASS_FULL_NAMES,
    CommonBuild,
    GearPiece,
    PlayerBuild,
    distinct_player_count,
    share_total,
)
from src.eso_build_o_rama.page_generator import PageGenerator  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT / "templates"
# Stored data tracked in the repo: the frozen u48-u50 archives and the u51
# sample fixture (the only one whose best players carry class_masteries).
STORED_DATA = {
    "u48": ROOT / "output" / "u48" / "builds.json",
    "u49": ROOT / "output" / "u49" / "builds.json",
    "u50": ROOT / "output" / "u50" / "builds.json",
    "u51-fixture": ROOT / "tests" / "fixtures" / "u51_sample_builds.json",
}

STATES = {"pure", "pure_assumed", "none_slotted", "subclassed", "partial", "unknown_class"}
SUMMARY_KEYS = {"base_class", "known_class", "state", "borrowed", "assumed", "lines", "masteries", "missing"}

# The id and href expressions trial.html used before the refresh (origin/main
# d968d5d, templates/trial.html lines 121/156 and 208), copied verbatim. The
# boss_anchor and build_href filters must keep producing these strings.
TRIAL_HTML_BOSS_ID = (
    "{{ boss_name.lower().replace(' ', '-').replace(\"'\", \"\").replace('&', 'and')"
    ".replace('/', '-').replace(':', '').replace(';', '') }}"
)
TRIAL_HTML_BUILD_HREF = (
    "{{ build.trial_name.lower().replace(' ', '-').replace(\"'\", \"\").replace(':', '').replace(';', '') }}"
    "-{{ build.boss_name.lower().replace(' ', '-').replace(\"'\", \"\").replace('&', 'and')"
    ".replace('/', '-').replace(':', '').replace(';', '') }}-{{ build.build_slug }}.html"
)

MYTHIC_ID = 501  # Thrassian Stranglers
# Complete 2-piece sets, with their u51 ids and catalogue fields.
MERCILESS, CRUSHING, GRAND_REJUV, SYMPHONY, NAZARAY, OZEZAN, TARCYR, TIMELESS = (
    369, 373, 318, 436, 633, 687, 876, 368)
SYNTHETIC_SETS = {
    "501": {"name": "Thrassian Stranglers", "type": "Mythic", "max_equip": 1, "esohub": "/en/sets/thrassian-stranglers"},
    "503": {"name": "Ring of the Wild Hunt", "type": "Mythic", "max_equip": 1, "esohub": "/en/sets/ring-of-the-wild-hunt"},
    "380": {"name": "Prophet's", "type": "Other", "max_equip": 1, "esohub": "/en/sets/prophets"},
    "127": {"name": "Deadly Strike", "type": "Dungeon", "max_equip": 5, "esohub": "/en/sets/deadly-strike"},
    "369": {"name": "Merciless Charge", "type": "Arena", "max_equip": 2, "perfected_id": 522,
            "esohub": "/en/sets/merciless-charge"},
    "522": {"name": "Perfected Merciless Charge", "type": "Arena", "max_equip": 2, "unperfected_id": 369,
            "esohub": "/en/sets/perfected-merciless-charge"},
    "373": {"name": "Crushing Wall", "type": "Arena", "max_equip": 2, "esohub": "/en/sets/crushing-wall"},
    "318": {"name": "Grand Rejuvenation", "type": "Arena", "max_equip": 2, "esohub": "/en/sets/grand-rejuvenation"},
    "436": {"name": "Symphony of Blades", "type": "Monster", "max_equip": 2, "esohub": "/en/sets/symphony-of-blades"},
    "633": {"name": "Nazaray", "type": "Monster", "max_equip": 2, "esohub": "/en/sets/nazaray"},
    "687": {"name": "Ozezan the Inferno", "type": "Monster", "max_equip": 2, "esohub": "/en/sets/ozezan-the-inferno"},
    "876": {"name": "Tarcyr", "type": None, "max_equip": 2, "esohub": "/en/sets/tarcyr"},
    "368": {"name": "Timeless Blessing", "type": "Trial", "max_equip": 2, "esohub": "/en/sets/timeless-blessing"},
}
TWO_PIECE_KEYS = {"name", "kind", "worn_by", "total", "leader_name", "leader_worn_by"}


# ---------------------------------------------------------------- fixtures


@pytest.fixture(scope="module")
def generator(tmp_path_factory):
    """One PageGenerator for the module; static assets (75MB) are not copied."""
    out = tmp_path_factory.mktemp("display-helpers")
    with mock.patch.object(PageGenerator, "_copy_static_assets"):
        return PageGenerator(template_dir=str(TEMPLATE_DIR), output_dir=str(out), update_prefix="u51")


@pytest.fixture(scope="module")
def synthetic_game_data():
    return GameData(update="test", abilities={}, skill_lines={}, mundus={}, sets=SYNTHETIC_SETS)


@pytest.fixture
def gen_synth(generator, synthetic_game_data):
    pg = copy.copy(generator)
    pg.game_data = synthetic_game_data
    return pg


@pytest.fixture
def gen_none(generator):
    pg = copy.copy(generator)
    pg.game_data = None
    return pg


@pytest.fixture(scope="module")
def real_game_data():
    data = GameData.load("u51")
    if data is None or data.update != "u51":
        pytest.skip("data/game/u51 bundle not imported")
    return data


def make_player(class_name="Arcanist", player_name="@someone", character_name="Some One",
                gear=None, sets_equipped=None, class_masteries=None, subclasses_padded=None):
    return PlayerBuild(
        player_name=player_name,
        character_name=character_name,
        class_name=class_name,
        role="dps",
        dps=100000.0,
        gear=gear or [],
        sets_equipped=sets_equipped or {},
        class_masteries=class_masteries,
        subclasses_padded=subclasses_padded or [],
    )


def make_build(subclasses, class_name="Arcanist", padded=None, best_padded=None,
               class_masteries=None, best=True, trial="Lucent Citadel",
               boss="Zilyesset / Count Ryelaz", slug="herald-curative-soldier-x-y"):
    player = make_player(class_name, class_masteries=class_masteries, subclasses_padded=best_padded) if best else None
    return CommonBuild(
        build_slug=slug,
        subclasses=list(subclasses),
        subclasses_padded=list(padded or []),
        best_player=player,
        all_players=[player] if player else [],
        trial_name=trial,
        boss_name=boss,
    )


def mythic_piece(set_id=MYTHIC_ID, set_name="Thrassian Stranglers", slot="legs"):
    return GearPiece(slot=slot, set_id=set_id, set_name=set_name, item_name=set_name)


def set_piece(set_id=127, set_name="Deadly Strike", slot="head"):
    return GearPiece(slot=slot, set_id=set_id, set_name=set_name)


# ------------------------------------------------- PlayerBuild display helpers


@pytest.mark.parametrize("player_name, expected", [
    ("@x", "@x"),
    ("@Some_Player", "@Some_Player"),
    ("nil", ""),
    ("NIL", ""),
    ("Nil", ""),
    (" nil ", ""),
    ("", ""),
    ("   ", ""),
])
def test_display_handle(player_name, expected):
    assert PlayerBuild(player_name=player_name).display_handle() == expected


# ------------------------------------------------- name map refactor is neutral


def test_display_name_outputs_unchanged():
    build = make_build(["Ass", "Herald", "Ardent"], class_name="Nightblade", padded=["Ardent"])
    assert build.get_display_name() == "Ardent Flame / Assassination / Herald of the Tome"
    assert build.get_display_name(abbreviated=True) == "Ardent / Assassination / Herald"
    assert build.get_display_parts() == [
        ("Ardent Flame", False, True),
        ("Assassination", True, False),
        ("Herald of the Tome", False, False),
    ]
    assert build.get_display_parts(abbreviated=True)[0] == ("Ardent", False, True)
    odd = make_build(["foo", "x", "Spear"])
    assert odd.get_display_name() == "Aedric Spear / Foo / Unknown"
    assert odd.get_display_name(abbreviated=True) == "Aedric / Foo / Unknown"


def test_canonical_order_covers_every_class_line():
    assert len(CLASS_LINE_ORDER) == 21
    assert set(CLASS_LINE_ORDER) == set().union(*CLASS_SKILL_LINES.values())
    assert all(abbr in SUBCLASS_FULL_NAMES for abbr in CLASS_LINE_ORDER)
    # Blocks follow CLASS_SKILL_LINES order (DK, Sorc, NB, Templar, Warden, Necro, Arcanist).
    for i, lines in enumerate(CLASS_SKILL_LINES.values()):
        assert set(CLASS_LINE_ORDER[3 * i:3 * i + 3]) == lines


# ------------------------------------------------- CommonBuild.get_class_summary


def test_summary_pure():
    s = make_build(["Herald", "Curative", "Soldier"]).get_class_summary()
    assert set(s) == SUMMARY_KEYS
    assert s["base_class"] == "Arcanist" and s["known_class"] is True
    assert s["state"] == "pure"
    assert s["borrowed"] == [] and s["assumed"] == []
    assert s["lines"] == ["Curative Runeforms", "Herald of the Tome", "Soldier of Apocrypha"]
    assert s["masteries"] == []
    assert s["missing"] == 0


@pytest.mark.parametrize("subclasses, class_name, missing, state", [
    (["Herald", "Curative", "Soldier"], "Arcanist", 0, "pure"),
    (["Herald", "x", "Curative"], "Arcanist", 1, "partial"),
    (["Ass", "Herald", "x"], "Nightblade", 1, "subclassed"),
    (["Herald", "x", "x"], "Arcanist", 2, "partial"),
    (["Resto", "x", "x"], "Nightblade", 2, "subclassed"),
    (["Herald", "Curative"], "Arcanist", 1, "partial"),
    (["Herald"], "Arcanist", 2, "partial"),
    (["X", "x", "x"], "Templar", 3, "partial"),
    ([], "Templar", 3, "partial"),
    (["Herald", "x", "x"], "", 2, "unknown_class"),
])
def test_summary_missing_counts_undetected_lines(subclasses, class_name, missing, state):
    s = make_build(subclasses, class_name=class_name).get_class_summary()
    assert s["missing"] == missing
    assert s["state"] == state
    assert s["missing"] == 3 - len(s["lines"])


def test_summary_dragonknight_casing_pure():
    s = make_build(["Ardent", "Draconic", "Earthen"], class_name="DragonKnight").get_class_summary()
    assert s["base_class"] == "Dragonknight"
    assert s["known_class"] is True
    assert s["state"] == "pure"


def test_summary_dragonknight_casing_subclassed_canonical_order():
    s = make_build(["Ardent", "Herald", "Dark"], class_name="DragonKnight").get_class_summary()
    assert s["base_class"] == "Dragonknight"
    assert s["state"] == "subclassed"
    # Sorcerer block (Dark Magic) before Arcanist block (Herald); not alphabetical.
    assert s["borrowed"] == ["Dark Magic", "Herald of the Tome"]


def test_summary_borrowed_canonical_not_alphabetical():
    # Alphabetical would give Aedric Spear first; canonical puts the DK block first.
    s = make_build(["Ass", "Spear", "Ardent"], class_name="Nightblade").get_class_summary()
    assert s["state"] == "subclassed"
    assert s["borrowed"] == ["Ardent Flame", "Aedric Spear"]
    assert s["lines"] == ["Aedric Spear", "Ardent Flame", "Assassination"]
    # Within the Sorcerer block: Dark Magic, Daedric Summoning, Storm Calling.
    s = make_build(["Daedric", "Dark", "Herald"], class_name="Arcanist").get_class_summary()
    assert s["borrowed"] == ["Dark Magic", "Daedric Summoning"]


def test_summary_partial_with_x_lines():
    s = make_build(["Ass", "Siphon", "x"], class_name="Nightblade").get_class_summary()
    assert s["state"] == "partial"
    assert s["borrowed"] == []
    assert s["lines"] == ["Assassination", "Siphoning"]


def test_summary_x_with_borrowed_is_subclassed():
    s = make_build(["Ass", "Herald", "x"], class_name="Nightblade").get_class_summary()
    assert s["state"] == "subclassed"
    assert s["borrowed"] == ["Herald of the Tome"]
    assert "Unknown" not in s["lines"]


def test_summary_all_x():
    s = make_build(["x", "x", "x"], class_name="Templar").get_class_summary()
    assert s["state"] == "partial"
    assert s["lines"] == []


def test_summary_fewer_than_three_lines_is_partial():
    assert make_build(["Herald"], class_name="Arcanist").get_class_summary()["state"] == "partial"
    assert make_build([], class_name="Arcanist").get_class_summary()["state"] == "partial"


def test_summary_pure_assumed():
    s = make_build(["Herald", "Curative", "Soldier"], padded=["Soldier", "Curative"]).get_class_summary()
    assert s["state"] == "pure_assumed"
    assert s["assumed"] == ["Curative Runeforms", "Soldier of Apocrypha"]
    assert s["borrowed"] == []


def test_summary_padded_taken_from_best_player_when_build_list_empty():
    s = make_build(["Herald", "Curative", "Soldier"], padded=[], best_padded=["Curative"]).get_class_summary()
    assert s["state"] == "pure_assumed"
    assert s["assumed"] == ["Curative Runeforms"]


def test_summary_all_padded_is_none_slotted():
    s = make_build(["Herald", "Curative", "Soldier"], padded=["Herald", "Curative", "Soldier"]).get_class_summary()
    assert s["state"] == "none_slotted"
    assert s["assumed"] == ["Herald of the Tome", "Curative Runeforms", "Soldier of Apocrypha"]


def test_summary_subclassed_and_padded():
    s = make_build(["Herald", "Ardent", "Curative"], padded=["Curative"]).get_class_summary()
    assert s["state"] == "subclassed"
    assert s["borrowed"] == ["Ardent Flame"]
    assert s["assumed"] == ["Curative Runeforms"]


@pytest.mark.parametrize("class_name, base", [("", "Unknown"), ("Bard", "Bard")])
def test_summary_unknown_class(class_name, base):
    s = make_build(["Herald", "Ardent", "x"], class_name=class_name).get_class_summary()
    assert s["state"] == "unknown_class"
    assert s["base_class"] == base and s["known_class"] is False
    assert s["borrowed"] == []
    assert s["lines"] == ["Ardent Flame", "Herald of the Tome"]


def test_summary_without_best_player():
    s = make_build(["Herald", "Ardent", "Spear"], best=False).get_class_summary()
    assert s["state"] == "unknown_class"
    assert s["base_class"] == "Unknown"
    assert s["masteries"] == []


@pytest.mark.parametrize("masteries, expected", [
    (None, []),
    ([], []),
    (["Shadow Ward", "Twilight Strike"], ["Shadow Ward", "Twilight Strike"]),
])
def test_summary_masteries(masteries, expected):
    build = make_build(["Ass", "Shadow", "Siphon"], class_name="Nightblade", class_masteries=masteries)
    s = build.get_class_summary()
    assert s["masteries"] == expected
    s["masteries"].append("mutated")
    assert build.best_player.class_masteries == masteries


def test_summary_covers_every_state():
    builds = [
        make_build(["Herald", "Curative", "Soldier"]),
        make_build(["Herald", "Curative", "Soldier"], padded=["Soldier"]),
        make_build(["Herald", "Curative", "Soldier"], padded=["Herald", "Curative", "Soldier"]),
        make_build(["Herald", "Ardent", "Soldier"]),
        make_build(["Herald", "x", "Soldier"]),
        make_build(["Herald", "x", "Soldier"], class_name=""),
    ]
    assert {b.get_class_summary()["state"] for b in builds} == STATES


# ------------------------------------------------- GameData mythic lookups


def test_game_data_mythic_lookup(synthetic_game_data):
    gd = synthetic_game_data
    assert gd.mythic_name(set_id=501) == "Thrassian Stranglers"
    assert gd.mythic_name(set_id="501") == "Thrassian Stranglers"
    assert gd.mythic_name(set_name="thrassian STRANGLERS ") == "Thrassian Stranglers"
    assert gd.mythic_name(set_id=503) == "Ring of the Wild Hunt"
    # 1-piece but not a mythic.
    assert gd.mythic_name(set_id=380) is None
    assert gd.mythic_name(set_name="Prophet's") is None
    assert gd.mythic_name(set_id=127, set_name="Deadly Strike") is None
    # A known id decides; an unknown id falls back to the name.
    assert gd.mythic_name(set_id=127, set_name="Thrassian Stranglers") is None
    assert gd.mythic_name(set_id=99999, set_name="Thrassian Stranglers") == "Thrassian Stranglers"
    assert gd.mythic_name() is None
    assert gd.mythic_name(set_id=0, set_name="") is None


def test_real_bundle_mythics(real_game_data):
    names = {real_game_data.mythic_name(set_id=set_id) for set_id in real_game_data.sets} - {None}
    assert len(names) == 33
    assert {"Oakensoul Ring", "Huntsman's Warmask", "Velothi Ur-Mage's Amulet"} <= names
    for one_piece in ("Prophet's", "Mad God's Dancing Shoes", "Rakkhat's Voidmantle", "Monomyth Reforged"):
        assert real_game_data.mythic_name(set_name=one_piece) is None
    assert real_game_data.mythic_name(set_id=501) == "Thrassian Stranglers"


# ------------------------------------------------- mythic_set filter


def test_mythic_set_by_set_id(gen_synth):
    player = make_player(gear=[set_piece(), mythic_piece()])
    assert gen_synth._mythic_set(player) == "Thrassian Stranglers"


def test_mythic_set_by_set_id_with_empty_set_name(gen_synth):
    player = make_player(gear=[mythic_piece(set_name="")])
    assert gen_synth._mythic_set(player) == "Thrassian Stranglers"


def test_mythic_set_name_fallback(gen_synth):
    gear = [set_piece(set_id=None), GearPiece(slot="ring1", set_id=None, set_name="Ring of the Wild Hunt")]
    player = make_player(gear=gear, sets_equipped={"Deadly Strike": 5, "Ring of the Wild Hunt": 1})
    assert gen_synth._mythic_set(player) == "Ring of the Wild Hunt"
    # sets_equipped alone (no gear at all) is enough.
    player = make_player(sets_equipped={"Ring of the Wild Hunt": 1})
    assert gen_synth._mythic_set(player) == "Ring of the Wild Hunt"


def test_mythic_set_none_worn(gen_synth):
    player = make_player(gear=[set_piece(), set_piece(set_id=380, set_name="Prophet's", slot="neck")],
                         sets_equipped={"Deadly Strike": 5, "Prophet's": 1})
    assert gen_synth._mythic_set(player) is None
    assert gen_synth._mythic_set(make_player()) is None


def test_mythic_filters_without_game_data(gen_none):
    player = make_player(gear=[mythic_piece()], sets_equipped={"Thrassian Stranglers": 1})
    assert gen_none._mythic_set(player) is None
    build = make_build(["Herald", "Curative", "Soldier"])
    build.best_player.gear = [mythic_piece()]
    assert gen_none._mythic_share(build) is None


def test_mythic_filters_tolerate_missing_input(gen_synth):
    undefined = Environment().undefined(name="nothing")
    for value in (None, undefined):
        assert gen_synth._mythic_set(value) is None
        assert gen_synth._mythic_share(value) is None
    assert gen_synth._mythic_share(make_build(["Herald", "Curative", "Soldier"], best=False)) is None


def test_mythic_set_real_bundle(generator, real_game_data):
    # Huntsman's Warmask pieces in u48/u49 have an empty item_name; set_id still resolves.
    huntsman_id = next(k for k, v in real_game_data.sets.items() if v.get("name") == "Huntsman's Warmask")
    gear = [GearPiece(slot="head", set_id=int(huntsman_id), set_name="Huntsman's Warmask", item_name="")]
    assert generator._mythic_set(make_player(gear=gear)) == "Huntsman's Warmask"


# ------------------------------------------------- mythic_share filter


def test_mythic_share_counts(gen_synth):
    best = make_player(player_name="@best", character_name="Best", gear=[set_piece(), mythic_piece()])
    by_name = make_player(player_name="@two", character_name="Two", sets_equipped={"Thrassian Stranglers": 1})
    other_mythic = make_player(player_name="@three", character_name="Three",
                               gear=[mythic_piece(set_id=503, set_name="Ring of the Wild Hunt")])
    no_mythic = make_player(player_name="@four", character_name="Four", gear=[set_piece()])
    build = CommonBuild(best_player=best, all_players=[best, by_name, other_mythic, no_mythic, best])
    share = gen_synth._mythic_share(build)
    # Players, not entries: best is listed twice but is one player (as the card's
    # player count and the page's Other players count them).
    assert share == {"name": "Thrassian Stranglers", "worn_by": 2, "total": 4}


def test_mythic_share_counts_a_player_once(gen_synth):
    """A player with several entries counts once, as wearing it if any entry does;
    anonymous players are told apart by report and character."""
    best = make_player(player_name="@best", gear=[mythic_piece()])
    again_without = make_player(player_name="@best", gear=[set_piece()])
    anon_a = make_player(player_name="nil", character_name="Anonymous 5", gear=[set_piece()])
    anon_b = make_player(player_name="nil", character_name="Anonymous 5", gear=[set_piece()])
    anon_a.report_code, anon_b.report_code = "R1", "R2"
    build = CommonBuild(best_player=best, all_players=[best, again_without, anon_a, anon_b])
    assert gen_synth._mythic_share(build) == {"name": "Thrassian Stranglers", "worn_by": 1, "total": 3}


def test_mythic_share_total_is_the_pages_player_count(gen_synth):
    """The share's total is the number _player_count gives; a player list
    shorter than build.count cannot be counted, so neither shows a count
    from it (no "worn by M of M" beside a larger player count)."""
    best = make_player(player_name="@best", gear=[mythic_piece()])
    again = make_player(player_name="@best", gear=[mythic_piece()])
    other = make_player(player_name="@other", gear=[set_piece()])
    whole = CommonBuild(best_player=best, all_players=[best, again, other], count=3, report_count=2)
    assert gen_synth._mythic_share(whole) == {"name": "Thrassian Stranglers", "worn_by": 1, "total": 2}
    assert PageGenerator._player_count(whole) == 2
    partial = CommonBuild(best_player=best, all_players=[best, other], count=5, report_count=4)
    assert gen_synth._mythic_share(partial) == {"name": "Thrassian Stranglers", "worn_by": None, "total": None}
    assert PageGenerator._player_count(partial) == 5


def test_a_build_saved_without_a_count_counts_its_stored_players(tmp_path):
    store = DataStore(builds_file=str(tmp_path / "builds.json"))
    players = [{"player_name": "@a", "character_name": "A", "class_name": "Arcanist", "role": "dps"},
               {"player_name": "@b", "character_name": "B", "class_name": "Arcanist", "role": "dps"}]
    assert store._deserialize_build({"build_slug": "x", "all_players": players}).count == 2
    assert store._deserialize_build({"build_slug": "x", "count": 7, "all_players": players}).count == 7


def test_mythic_share_best_without_mythic(gen_synth):
    best = make_player(gear=[set_piece()])
    other = make_player(gear=[mythic_piece()])
    assert gen_synth._mythic_share(CommonBuild(best_player=best, all_players=[best, other])) is None


def test_mythic_share_empty_all_players_has_no_counts(gen_synth):
    best = make_player(gear=[mythic_piece()])
    assert gen_synth._mythic_share(CommonBuild(best_player=best, all_players=[])) == {
        "name": "Thrassian Stranglers", "worn_by": None, "total": None,
    }


def test_mythic_share_aggregated_build_has_no_counts(gen_synth):
    best = make_player(gear=[mythic_piece()])
    other = make_player(player_name="@two", character_name="Two", gear=[mythic_piece()])
    for all_players in ([], [best, other]):
        build = CommonBuild(best_player=best, all_players=all_players, is_aggregated=True)
        assert gen_synth._mythic_share(build) == {
            "name": "Thrassian Stranglers", "worn_by": None, "total": None,
        }
    # The same players on a normal build are counted.
    assert gen_synth._mythic_share(CommonBuild(best_player=best, all_players=[best, other])) == {
        "name": "Thrassian Stranglers", "worn_by": 2, "total": 2,
    }


def test_mythic_share_one_player_has_no_counts(gen_synth):
    """The one-player rule: a build only one player used lists the mythic with
    no "worn by 1 of 1", however many entries that player has."""
    best = make_player(player_name="@best", gear=[mythic_piece()])
    again = make_player(player_name="@best", character_name="Alt", gear=[set_piece()])
    anon = make_player(player_name="nil", character_name="Anonymous 5", gear=[mythic_piece()])
    anon.report_code = "R1"
    anon_again = copy.copy(anon)
    no_counts = {"name": "Thrassian Stranglers", "worn_by": None, "total": None}
    for model, players in ((best, [best]), (best, [best, again]), (anon, [anon, anon_again])):
        build = CommonBuild(best_player=model, all_players=players)
        assert gen_synth._mythic_share(build) == no_counts, players
    # A second player brings the counts back, even one without the mythic.
    other = make_player(player_name="@other", gear=[set_piece()])
    assert gen_synth._mythic_share(CommonBuild(best_player=best, all_players=[best, again, other])) == {
        "name": "Thrassian Stranglers", "worn_by": 1, "total": 2,
    }


def test_distinct_player_count():
    """Players once each by identity_key; None without a whole list to count."""
    a = make_player(player_name="@a")
    a_alt = make_player(player_name="@a", character_name="Alt")
    anon_r1 = make_player(player_name="nil", character_name="Anonymous 5")
    anon_r2 = make_player(player_name="NIL", character_name="Anonymous 5")
    anon_r1.report_code, anon_r2.report_code = "R1", "R2"
    assert distinct_player_count(CommonBuild(all_players=[a, a_alt, anon_r1, anon_r2])) == 3
    assert distinct_player_count(CommonBuild(all_players=[a, a_alt])) == 1
    assert distinct_player_count(CommonBuild(all_players=[])) is None
    assert distinct_player_count(CommonBuild(all_players=[a, anon_r1], count=5)) is None
    whole = CommonBuild(all_players=[a, a_alt, anon_r1], count=3)
    assert distinct_player_count(whole) == PageGenerator._player_count(whole) == 2


def test_share_total():
    """The one-player rule in one place: a share's M is the build's different
    players when there are 2 or more and the build is not aggregated, else
    None. The tables still count a one-player build's player."""
    a = make_player(player_name="@a")
    a_alt = make_player(player_name="@a", character_name="Alt")
    b = make_player(player_name="@b")
    assert share_total(CommonBuild(all_players=[a, a_alt, b])) == 2
    one = CommonBuild(all_players=[a, a_alt])                     # one player, two entries
    assert share_total(one) is None and PageGenerator._player_count(one) == 1
    assert share_total(CommonBuild(all_players=[a])) is None
    assert share_total(CommonBuild(all_players=[a, b], count=5)) is None    # cannot be counted
    assert share_total(CommonBuild(all_players=[a, b], is_aggregated=True)) is None
    assert share_total(CommonBuild()) is None


def test_player_counters_never_raise(caplog):
    """Trial pages render without a try, so neither counter raises: a list it
    cannot read (or a count that is not a number) counts as no list, logged
    as an error; no list at all is not an error."""
    unreadable = [
        CommonBuild(build_slug="dict-entry", all_players=[{"player_name": "@a"}]),
        CommonBuild(build_slug="none-entry", all_players=[make_player(), None]),
        CommonBuild(build_slug="odd-count", all_players=[make_player()], count="many"),
        Environment().undefined(name="build"),
    ]
    for counter in (distinct_player_count, share_total):
        for build in unreadable:
            caplog.clear()
            with caplog.at_level(logging.ERROR):
                assert counter(build) is None
            assert [rec.levelno for rec in caplog.records] == [logging.ERROR], (counter.__name__, build)
        for build in (None, object(), CommonBuild()):
            caplog.clear()
            with caplog.at_level(logging.ERROR):
                assert counter(build) is None
            assert not caplog.records, (counter.__name__, build)


# ------------------------------------------------- two_piece_share filter


def monster(set_id, name):
    """Head and shoulders of a monster set: complete on both bars."""
    return [GearPiece(slot="head", set_id=set_id, set_name=name, item_name=f"{name} Mask"),
            GearPiece(slot="shoulders", set_id=set_id, set_name=name, item_name=f"{name} Pauldrons")]


def staff(set_id, name, bar=2):
    """A two-handed staff of a weapon set: complete on its own bar only."""
    slot = "backup_main_hand" if bar == 2 else "main_hand"
    return [GearPiece(slot=slot, set_id=set_id, set_name=name, item_name=f"{name} Inferno Staff")]


def wearer(handle, *gear, role="dps", report="R1", character=None):
    """One entry, wearing the given parts (lists of pieces)."""
    return PlayerBuild(player_name=handle, character_name=character or handle.lstrip("@"),
                       class_name="Arcanist", role=role, dps=100000.0, report_code=report,
                       gear=[piece for part in gear for piece in part])


def two_piece_build(model, *others, sets=("Deadly Strike",), **kw):
    """A build whose model player's entry is listed first, then the other entries."""
    return CommonBuild(build_slug="ardent-herald-soldier-deadly-strike-x", sets=list(sets), best_player=model,
                       all_players=[model, *others], trial_name="Rockgrove", boss_name="Oaxiltso", **kw)


def line(name, kind, worn_by=None, total=None, leader_name=None, leader_worn_by=None):
    return {"name": name, "kind": kind, "worn_by": worn_by, "total": total,
            "leader_name": leader_name, "leader_worn_by": leader_worn_by}


def test_two_piece_share_lists_the_models_sets_in_the_helpers_order(gen_synth):
    """One line per complete 2-piece set of the model player, as the helper sorts
    them (Monster, Arena, 2-piece, then name). A monster set the table types None
    (Tarcyr) is Monster and a Trial-typed weapon set (Timeless Blessing, an Asylum
    weapon) is Arena; a perfected piece counts as its set. A set already listed
    as a signature set is left out."""
    model = wearer("@model", monster(TARCYR, "Tarcyr"), staff(TIMELESS, "Timeless Blessing", bar=1),
                   staff(522, "Perfected Merciless Charge"))
    other = wearer("@other", monster(TARCYR, "Tarcyr"))
    assert gen_synth._two_piece_share(two_piece_build(model, other)) == [
        line("Tarcyr", "Monster", 2, 2),
        line("Merciless Charge", "Arena", 1, 2),
        line("Timeless Blessing", "Arena", 1, 2),
    ]
    listed = two_piece_build(model, other, sets=("Deadly Strike", "Perfected Merciless Charge"))
    assert [item["name"] for item in gen_synth._two_piece_share(listed)] == ["Tarcyr", "Timeless Blessing"]


def test_two_piece_share_counts_players_not_entries(gen_synth):
    """worn_by of total counts players once by identity_key: a player wears a set
    if any of their entries does, and anonymous players are told apart by report."""
    model = wearer("@model", staff(MERCILESS, "Merciless Charge"))
    model_again = wearer("@model", staff(CRUSHING, "Crushing Wall"), report="R2")
    other = wearer("@other", staff(MERCILESS, "Merciless Charge"))
    other_again = wearer("@other", staff(MERCILESS, "Merciless Charge"), report="R2")
    anon_r1 = wearer("nil", staff(MERCILESS, "Merciless Charge"), character="Anonymous 5", report="R1")
    anon_r2 = wearer("nil", character="Anonymous 5", report="R2")
    build = two_piece_build(model, model_again, other, other_again, anon_r1, anon_r2)
    assert gen_synth._two_piece_share(build) == [line("Merciless Charge", "Arena", 3, 4)]


def test_two_piece_share_without_a_whole_player_list_has_no_counts(gen_synth):
    """A list shorter than build.count cannot be counted: the line is listed with
    no share and no leader (the whole list would give both)."""
    model = wearer("@model", staff(CRUSHING, "Crushing Wall"))
    others = [wearer(f"@p{i}", staff(MERCILESS, "Merciless Charge")) for i in range(3)]
    assert gen_synth._two_piece_share(two_piece_build(model, *others, count=9)) == [line("Crushing Wall", "Arena")]
    assert gen_synth._two_piece_share(two_piece_build(model, *others)) == [
        line("Crushing Wall", "Arena", 1, 4, "Merciless Charge", 3)]


def test_two_piece_share_aggregated_build_has_no_lines(gen_synth):
    """Top Builds pages list no 2-piece sets: the model's pick says little about
    an aggregate's players."""
    model = wearer("@model", staff(MERCILESS, "Merciless Charge"))
    other = wearer("@other", staff(MERCILESS, "Merciless Charge"))
    assert gen_synth._two_piece_share(two_piece_build(model, other, is_aggregated=True)) == []
    assert gen_synth._two_piece_share(two_piece_build(model, other)) == [line("Merciless Charge", "Arena", 2, 2)]


def test_two_piece_share_one_player_has_no_counts(gen_synth):
    """The one-player rule, through share_total: the set is listed with no share
    and no leader, however many entries the one player has."""
    model = wearer("@model", staff(CRUSHING, "Crushing Wall"))
    model_again = wearer("@model", staff(MERCILESS, "Merciless Charge"), report="R2")
    for again in ((), (model_again,)):
        assert gen_synth._two_piece_share(two_piece_build(model, *again)) == [line("Crushing Wall", "Arena")]
    # A second player brings the counts back, even one without the set.
    other = wearer("@other")
    assert gen_synth._two_piece_share(two_piece_build(model, model_again, other)) == [
        line("Crushing Wall", "Arena", 1, 2)]


def test_two_piece_share_without_game_data_or_input(gen_synth, gen_none, caplog):
    build = two_piece_build(wearer("@model", staff(MERCILESS, "Merciless Charge")), wearer("@other"))
    assert gen_none._two_piece_share(build) == []
    undefined = Environment().undefined(name="nothing")
    no_model = two_piece_build(wearer("@model"), wearer("@other"))
    no_model.best_player = None
    undefined_model = two_piece_build(wearer("@model"), wearer("@other"))
    undefined_model.best_player = undefined
    no_gear = two_piece_build(wearer("@model"), wearer("@other", staff(MERCILESS, "Merciless Charge")))
    with caplog.at_level(logging.ERROR):
        for value in (None, undefined, no_model, undefined_model, no_gear):
            assert gen_synth._two_piece_share(value) == [], value
    assert not caplog.records


def test_two_piece_leader_only_when_strictly_more_players_wear_it(gen_synth):
    model = wearer("@model", staff(CRUSHING, "Crushing Wall"))
    same = wearer("@same", staff(CRUSHING, "Crushing Wall"))
    one, two = (wearer(h, staff(MERCILESS, "Merciless Charge")) for h in ("@one", "@two"))
    # A tie with the model's set gives no note: 1 against 1, then 2 against 2.
    assert gen_synth._two_piece_share(two_piece_build(model, one)) == [line("Crushing Wall", "Arena", 1, 2)]
    assert gen_synth._two_piece_share(two_piece_build(model, same, one, two)) == [
        line("Crushing Wall", "Arena", 2, 4)]
    assert gen_synth._two_piece_share(two_piece_build(model, one, two)) == [
        line("Crushing Wall", "Arena", 1, 3, "Merciless Charge", 2)]


def test_a_front_bar_set_is_not_a_rival_of_a_back_bar_line(gen_synth):
    """A weapon line's rivals are complete on the same bars: front-bar Grand
    Rejuvenation does not compete with a back-bar Crushing Wall."""
    model = wearer("@model", staff(CRUSHING, "Crushing Wall", bar=2), role="healer")
    front = [wearer(f"@h{i}", staff(GRAND_REJUV, "Grand Rejuvenation", bar=1), role="healer") for i in range(3)]
    assert gen_synth._two_piece_share(two_piece_build(model, *front)) == [line("Crushing Wall", "Arena", 1, 4)]
    back = [wearer(f"@h{i}", staff(GRAND_REJUV, "Grand Rejuvenation", bar=2), role="healer") for i in range(3)]
    assert gen_synth._two_piece_share(two_piece_build(model, *back)) == [
        line("Crushing Wall", "Arena", 1, 4, "Grand Rejuvenation", 3)]


def test_a_set_the_model_wears_is_never_a_rival(gen_synth):
    """The model wears Merciless Charge on the front bar; others wearing it on the
    back bar fill the Crushing Wall line's slots, but it is not a rival."""
    model = wearer("@model", staff(MERCILESS, "Merciless Charge", bar=1), staff(CRUSHING, "Crushing Wall", bar=2))
    others = [wearer(f"@p{i}", staff(MERCILESS, "Merciless Charge", bar=2)) for i in range(3)]
    assert gen_synth._two_piece_share(two_piece_build(model, *others)) == [
        line("Crushing Wall", "Arena", 1, 4),
        line("Merciless Charge", "Arena", 4, 4),
    ]


def test_a_tie_between_rivals_names_the_alphabetically_first(gen_synth):
    model = wearer("@model", monster(SYMPHONY, "Symphony of Blades"), role="healer")
    ozezan = [wearer(f"@o{i}", monster(OZEZAN, "Ozezan the Inferno"), role="healer") for i in range(3)]
    nazaray = [wearer(f"@n{i}", monster(NAZARAY, "Nazaray"), role="healer") for i in range(2)]
    # Listed first and tied at 2, Ozezan the Inferno still loses to Nazaray.
    assert gen_synth._two_piece_share(two_piece_build(model, *ozezan[:2], *nazaray)) == [
        line("Symphony of Blades", "Monster", 1, 5, "Nazaray", 2)]
    # More wearers win before the name does.
    assert gen_synth._two_piece_share(two_piece_build(model, *ozezan, *nazaray)) == [
        line("Symphony of Blades", "Monster", 1, 6, "Ozezan the Inferno", 3)]


def test_the_leader_count_takes_wearers_in_any_group(gen_synth):
    """The model's back-bar Crushing Wall is worn by 1 player. Merciless Charge is
    complete on the back bar for 3 players of the model's role and only on the
    front bar for 1 more: the 3 make it lead, and all 4 are shown."""
    model = wearer("@model", staff(CRUSHING, "Crushing Wall", bar=2))
    back = [wearer(f"@b{i}", staff(MERCILESS, "Merciless Charge", bar=2)) for i in range(3)]
    front = wearer("@front", staff(MERCILESS, "Merciless Charge", bar=1))
    assert gen_synth._two_piece_share(two_piece_build(model, *back, front)) == [
        line("Crushing Wall", "Arena", 1, 5, "Merciless Charge", 4)]


def test_a_rival_worn_only_by_another_role_gives_no_note(gen_synth):
    """The gate counts entries in the model's role (any case); the shown count
    takes every role."""
    model = wearer("@model", staff(CRUSHING, "Crushing Wall"))
    tanks = [wearer(f"@t{i}", staff(MERCILESS, "Merciless Charge"), role="tank") for i in range(3)]
    assert gen_synth._two_piece_share(two_piece_build(model, *tanks)) == [line("Crushing Wall", "Arena", 1, 4)]
    dps = [wearer("@d1", staff(MERCILESS, "Merciless Charge")),
           wearer("@d2", staff(MERCILESS, "Merciless Charge"), role="DPS")]
    assert gen_synth._two_piece_share(two_piece_build(model, *tanks, *dps)) == [
        line("Crushing Wall", "Arena", 1, 6, "Merciless Charge", 5)]


def test_the_model_is_never_counted_for_a_rival(gen_synth):
    """The model player's other entry wears the rival: the model counts for
    neither the gate nor the shown number (as on the u48 Ozara page)."""
    model = wearer("@model", staff(CRUSHING, "Crushing Wall"))
    model_again = wearer("@model", staff(MERCILESS, "Merciless Charge"), report="R2")
    one, two = (wearer(h, staff(MERCILESS, "Merciless Charge")) for h in ("@one", "@two"))
    # 2 players wear it, but only 1 besides the model: not more than the model's 1.
    assert gen_synth._two_piece_share(two_piece_build(model, model_again, one)) == [
        line("Crushing Wall", "Arena", 1, 2)]
    assert gen_synth._two_piece_share(two_piece_build(model, model_again, one, two)) == [
        line("Crushing Wall", "Arena", 1, 3, "Merciless Charge", 2)]


def test_two_piece_share_never_raises(gen_synth, caplog):
    """A failure costs the lines, not the page: [] and one ERROR naming the
    build's page, whether the helper raises or the stored gear is unreadable."""
    def build():
        return two_piece_build(wearer("@model", staff(MERCILESS, "Merciless Charge")),
                               wearer("@other", staff(MERCILESS, "Merciless Charge")))

    unreadable_model, unreadable_other = build(), build()
    unreadable_model.best_player.gear = 5
    unreadable_other.all_players[1].gear = 5
    cases = [(build(), mock.patch.object(GameData, "complete_two_piece_sets", side_effect=RuntimeError("boom"))),
             (unreadable_model, contextlib.nullcontext()),
             (unreadable_other, contextlib.nullcontext())]
    for case, patch in cases:
        caplog.clear()
        with patch, caplog.at_level(logging.ERROR):
            assert gen_synth._two_piece_share(case) == []
        errors = [rec.getMessage() for rec in caplog.records if rec.levelno >= logging.ERROR]
        assert len(errors) == 1, errors
        assert PageGenerator.build_page_filename(case) in errors[0], errors
    assert gen_synth._two_piece_share(build()) == [line("Merciless Charge", "Arena", 2, 2)]


# ------------------------------------------------- slot_label filter


@pytest.mark.parametrize("slot, label", [
    ("head", "Head"), ("chest", "Chest"), ("shoulders", "Shoulders"), ("belt", "Belt"),
    ("hands", "Hands"), ("legs", "Legs"), ("feet", "Feet"), ("neck", "Neck"),
    ("ring1", "Ring 1"), ("ring2", "Ring 2"),
    ("main_hand", "Main hand"), ("off_hand", "Off hand"),
    ("backup_main_hand", "Back bar main hand"), ("backup_off_hand", "Back bar off hand"),
    ("slot_14", "Slot 14"), ("slot_15", "Slot 15"),
    ("", ""), (None, ""),
])
def test_slot_label(slot, label):
    assert PageGenerator._slot_label(slot) == label


# ------------------------------------------------- boss_anchor / build_href


def _known_names():
    trials = [t["name"] for t in json.loads((ROOT / "data" / "trials.json").read_text(encoding="utf-8"))["trials"]]
    bosses = json.loads((ROOT / "data" / "trial_bosses.json").read_text(encoding="utf-8"))["trial_bosses"]
    pairs = [(trial, boss) for trial, names in bosses.items() for boss in names]
    for trial in trials:
        pairs.append((trial, "Trash Builds"))
    # Names seen in stored data that trial_bosses.json spells differently.
    pairs += [("Lucent Citadel", "Arcane Knot/Xoryn"), ("Lucent Citadel", "Zilyesset & Count Ryelaz")]
    return pairs


KNOWN_PAIRS = _known_names()
TRICKY_BOSSES = ["Zilyesset & Count Ryelaz", "Zilyesset / Count Ryelaz", "Arcane Knot/Xoryn", "Z'Maja",
                 "Zhaj'hassa the Forgotten", "Boss: Phase; Two", "Lylanar and Turlassil"]


@pytest.mark.parametrize("boss", sorted({b for _, b in KNOWN_PAIRS} | set(TRICKY_BOSSES)))
def test_boss_anchor_matches_trial_html(boss):
    expected = Environment().from_string(TRIAL_HTML_BOSS_ID).render(boss_name=boss)
    assert PageGenerator._boss_anchor(boss) == expected


def test_boss_anchor_examples():
    assert PageGenerator._boss_anchor("Zilyesset & Count Ryelaz") == "zilyesset-and-count-ryelaz"
    assert PageGenerator._boss_anchor("Zilyesset / Count Ryelaz") == "zilyesset---count-ryelaz"
    assert PageGenerator._boss_anchor("Z'Maja") == "zmaja"
    assert PageGenerator._boss_anchor(None) == ""


@pytest.mark.parametrize("trial, boss", KNOWN_PAIRS)
def test_build_href_matches_trial_html(trial, boss):
    build = make_build(["Herald", "Ardent", "Spear"], trial=trial, boss=boss,
                       slug="ardent-herald-spear-deadly-strike-perfected-sul-xans-torment")
    expected = Environment().from_string(TRIAL_HTML_BUILD_HREF).render(build=build)
    assert PageGenerator._build_href(build) == expected == PageGenerator.build_page_filename(build)


def test_known_names_have_no_colon_or_semicolon():
    # trial.html also stripped ':' and ';' but build_page_filename (the file on disk)
    # never did; the two only agree while no trial or boss name contains them.
    for trial, boss in KNOWN_PAIRS:
        assert not set(":;") & set(trial + boss), (trial, boss)


def test_build_href_missing_input():
    assert PageGenerator._build_href(None) == ""
    assert PageGenerator._build_href(Environment().undefined(name="build")) == ""


# ------------------------------------------------- Jinja registration


def test_filters_registered_and_render(generator):
    for name in ("mythic_set", "mythic_share", "two_piece_share", "slot_label", "boss_anchor", "build_href"):
        assert name in generator.env.filters
    tmpl = generator.env.from_string(
        "{{ slot|slot_label }}|{{ boss|boss_anchor }}|{{ build|build_href }}|"
        "{{ player|mythic_set }}|{{ (build|mythic_share) is none }}|{{ missing|mythic_set }}|"
        "{{ missing|mythic_share }}|{{ missing|slot_label }}|{{ missing|boss_anchor }}|"
        "{{ build|two_piece_share }}|{{ missing|two_piece_share }}"
    )
    build = make_build(["Herald", "Curative", "Soldier"], boss="Zilyesset & Count Ryelaz", slug="s")
    out = tmpl.render(slot="backup_off_hand", boss=build.boss_name, build=build, player=build.best_player)
    assert out == (
        "Back bar off hand|zilyesset-and-count-ryelaz|lucent-citadel-zilyesset-and-count-ryelaz-s.html|"
        "None|True|None|None|||[]|[]"
    )
    # The u51 tables know the synthetic sets' ids, so the registered filter reads them.
    lines = generator.env.from_string(
        "{% for s in build|two_piece_share %}{{ s.name }} {{ s.kind }} {{ s.worn_by }}/{{ s.total }} "
        "{{ s.leader_worn_by }} {{ s.leader_name }}{% endfor %}")
    model = wearer("@model", staff(CRUSHING, "Crushing Wall"))
    others = [wearer(f"@p{i}", staff(MERCILESS, "Merciless Charge")) for i in range(2)]
    assert lines.render(build=two_piece_build(model, *others)) == "Crushing Wall Arena 1/3 2 Merciless Charge"


# ------------------------------------------------- real stored data (u48-u51)


@pytest.mark.parametrize("dataset", sorted(STORED_DATA))
def test_helpers_never_raise_on_stored_data(dataset, generator, gen_none):
    path = STORED_DATA[dataset]
    assert path.is_file(), f"{path} is tracked in git and should be present"
    builds = DataStore(builds_file=str(path)).get_all_builds()
    assert builds
    anchor_tmpl = Environment().from_string(TRIAL_HTML_BOSS_ID)
    href_tmpl = Environment().from_string(TRIAL_HTML_BUILD_HREF)
    two_piece_names = {entry.get("name") for entry in (generator.game_data.sets if generator.game_data else {}).values()
                       if entry.get("max_equip") == 2}
    with_mythic = with_two_piece = 0
    for build in builds:
        summary = build.get_class_summary()
        assert set(summary) == SUMMARY_KEYS
        assert summary["state"] in STATES
        assert summary["known_class"] == (summary["base_class"] in CLASS_SKILL_LINES)
        assert summary["masteries"] == list(build.best_player.class_masteries or [])
        assert summary["missing"] == 3 - len(summary["lines"])
        mythic = generator._mythic_set(build.best_player)
        share = generator._mythic_share(build)
        if mythic:
            with_mythic += 1
            assert share["name"] == mythic
            # Counts iff the list is whole, the build is not aggregated and
            # at least 2 different players used it (the one-player rule).
            players = len({p.identity_key() for p in build.all_players})
            countable = bool(build.all_players) and build.count == len(build.all_players)
            if countable and not build.is_aggregated and players >= 2:
                assert 1 <= share["worn_by"] <= share["total"] == players
            else:
                assert share["worn_by"] is None and share["total"] is None
        else:
            assert share is None
        assert gen_none._mythic_set(build.best_player) is None
        assert gen_none._mythic_share(build) is None
        # Complete 2-piece lines: catalogue max_equip-2 sets, never a signature set;
        # counts iff the list is whole, the build is not aggregated and 2 or more
        # different players used it; a leader only with strictly more wearers. No
        # bound on worn_by + leader_worn_by: a player counts for each set they wore.
        lines = generator._two_piece_share(build)
        with_two_piece += bool(lines)
        signature = {PageGenerator._set_name_key(name) for name in build.sets}
        players = len({p.identity_key() for p in build.all_players})
        counted = bool(build.all_players) and build.count == len(build.all_players) and not build.is_aggregated
        for item in lines:
            assert set(item) == TWO_PIECE_KEYS
            assert item["name"] in two_piece_names and item["kind"] in ("Monster", "Arena", "2-piece")
            assert PageGenerator._set_name_key(item["name"]) not in signature
            if counted and players >= 2:
                assert 1 <= item["worn_by"] <= item["total"] == players
                if item["leader_name"] is None:
                    assert item["leader_worn_by"] is None
                else:
                    assert item["leader_name"] in two_piece_names and item["leader_name"] != item["name"]
                    assert item["leader_worn_by"] > item["worn_by"]
            else:
                assert item == dict(item, worn_by=None, total=None, leader_name=None, leader_worn_by=None)
        assert gen_none._two_piece_share(build) == []
        for player in build.all_players:
            generator._mythic_set(player)
            assert player.display_handle() in ("", player.player_name)
            for piece in player.gear:
                assert generator._slot_label(piece.slot)
        assert generator._boss_anchor(build.boss_name) == anchor_tmpl.render(boss_name=build.boss_name)
        assert generator._build_href(build) == href_tmpl.render(build=build)
    if generator.game_data is not None:
        # Most best players wear a mythic in every update (396/301/384/404 at analysis time).
        assert with_mythic > len(builds) // 2
        # and a complete 2-piece set (453/369/505 of 489/404/545 builds, 6 of the fixture's 8).
        assert with_two_piece > len(builds) // 2
