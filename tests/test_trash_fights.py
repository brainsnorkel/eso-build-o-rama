"""
Trash fight selection (TrialScanner._get_trash_fights and the scan loop), with
realistic fight lists and no API calls.

Lucent Citadel's Xoryn run-up ("Xoryn / Defense Prism / Baron Rize", the fight
just before the Xoryn kill, no difficulty) passed every trash test:
no difficulty, not a wipe, between the first and last boss. Being the longest,
it was always picked as a trash fight, and when the report's own Defense Prism
kill gave no players the scan also published it as Defense Prism, so its
players counted under both. Trash now skips fights the report publishes for a
boss (every trial) and, in Lucent Citadel only, fights whose name names a
listed boss of the trial.

Durations seen offline (builds.json keeps fight_id but not trash fight names,
so names cannot be checked there): LC trash fights are either short pulls of
24-91 s or long fights of about 220-620 s, with nothing in between. The long
group holds every run-up published as Defense Prism (223.5-609 s, e.g.
pZbR7hWGJ4VkHgNq 65 at 223.5 s) and unpublished ones of 300-619 s that are
very likely run-ups too. Outside LC the only trash fight over 200 s is Sanctum
Ophidia Qc29T8B6nK37pm4r 9 (322.7 s, just before a 41.6 s Ozara kill). Its name
is unknown offline, so the name rule is limited to Lucent Citadel: other trials
keep every trash fight whatever ESO Logs names it, and the fight-id rule alone
stops a double count there. Every exclusion is logged.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.eso_build_o_rama.models import Ability, GearPiece, PlayerBuild
from src.eso_build_o_rama.trial_scanner import TrialScanner

LC = "Lucent Citadel"
LC_ZONE = 18
LC_ENCOUNTERS = [
    {"id": 58, "name": "Count Ryelaz and Zilyesset"},
    {"id": 59, "name": "Orphic Shattered Shard"},
    {"id": 60, "name": "Xoryn"},
]
RUN_UP = "Xoryn / Defense Prism / Baron Rize"


def _fight(fight_id, name, start_s, seconds, difficulty=122, kill=True):
    """An ESO Logs fight: bosses have a difficulty, trash pulls have none and no kill flag."""
    fight = {"id": fight_id, "name": name,
             "startTime": start_s * 1000, "endTime": (start_s + seconds) * 1000}
    if difficulty:
        fight["difficulty"] = difficulty
        fight["kill"] = kill
    return fight


def _trash(fight_id, name, start_s, seconds):
    return _fight(fight_id, name, start_s, seconds, difficulty=None)


# A Lucent Citadel report shaped like live U51 ones (e.g. JkZ9rXxR8cp24yCt):
# trash pulls between bosses, the own Defense Prism kill with a difficulty, an
# earlier run-up that ended in a Xoryn wipe, and the run-up before the Xoryn kill.
LC_FIGHTS = [
    _fight(9, "Zilyesset / Count Ryelaz", 0, 94),
    _trash(10, "Lucent Sentinel", 200, 31),
    _trash(11, "Baron Rize", 300, 45),
    _fight(13, "Cavot Agnan", 400, 91),
    _trash(14, "Fleshspawn", 600, 22),
    _trash(15, "Arcane Knot", 700, 77),
    {**_trash(16, "Lucent Sentinel", 800, 40), "kill": False},  # trash wipe: not trash
    _fight(21, "Orphic Shattered Shard", 900, 128),
    _trash(22, "Gloomy Harvester", 1100, 58),
    _fight(24, "Defense Prism / Baron Rize", 1200, 67),
    _trash(25, RUN_UP, 1300, 598),
    _fight(26, "Xoryn", 1900, 60, kill=False),
    _trash(27, RUN_UP, 2000, 538),
    _fight(28, "Xoryn", 2540, 101),
]
LC_PULLS = [14, 10, 11, 22, 15]  # the real trash pulls, shortest first
# The same report without the earlier run-up and Xoryn wipe
ONE_RUN_UP = [f for f in LC_FIGHTS if f["id"] not in (25, 26)]

# A trial without composite boss fights: every trash pull between the first and
# last boss stays trash, including pulls whose names merely contain a boss name.
RG_FIGHTS = [
    _trash(1, "Havocrel Butcher", 0, 40),  # before the first boss: not counted
    _fight(2, "Basks-In-Snakes", 100, 120),
    _trash(3, "Sul-Xan Soulweaver", 300, 35),
    _fight(4, "Oaxiltso", 400, 150),
    _trash(5, "Oaxiltso's Noxious Sludge", 600, 64),
    _fight(6, "Flame-Herald Bahsei", 700, 200),
    _trash(7, "Havocrel Annihilator", 1000, 71),
    _fight(8, "Ash Titan", 1100, 60),
    _trash(9, "Sul-Xan Bloodseeker", 1200, 18),
    _fight(10, "Xalvakka", 1300, 180, kill=False),  # wipe; not trash either
    _fight(11, "Xalvakka", 1600, 170),
    _trash(12, "Havocrel Torturer", 1800, 30),  # after the last boss: not counted
]
RG_TRASH = [9, 3, 5, 7]

# Sanctum Ophidia shaped like Qc29T8B6nK37pm4r: a long no-difficulty fight (9,
# 322.7 s) just before a short Ozara kill. If ESO Logs names it after Ozara, or
# as a composite of listed bosses, it is still trash outside Lucent Citadel.
SO = "Sanctum Ophidia"
SO_FIGHTS = [
    _fight(2, "Possessed Mantikora", 0, 150),
    _trash(3, "Serpent Commander", 200, 40),
    _fight(5, "Stonebreaker", 300, 90),
    _trash(7, "Ozara / Stonebreaker", 500, 61),
    _trash(9, "Ozara", 600, 322.7),
    _fight(10, "Ozara", 1000, 41.6),
    _trash(11, "Ozara's Mantikora", 1100, 33),
    _fight(12, "The Serpent", 1200, 200),
]
SO_TRASH = [11, 3, 7, 9]


def _ids(fights):
    return [f["id"] for f in fights]


def _report(code, fights):
    return {"code": code, "fights": fights}


class TestGetTrashFights:

    def setup_method(self):
        self.scanner = TrialScanner(api_client=object())

    def test_lucent_citadel_run_ups_are_not_trash(self):
        trash = self.scanner._get_trash_fights(_report("LC", LC_FIGHTS), LC)
        assert _ids(trash) == LC_PULLS
        assert RUN_UP not in [f["name"] for f in trash]

    def test_fights_published_for_a_boss_are_not_trash(self):
        # A fight with no difficulty and no boss name, published for a boss
        trash = self.scanner._get_trash_fights(_report("LC", LC_FIGHTS), LC, {11, 24})
        assert _ids(trash) == [14, 10, 22, 15]

    def test_each_exclusion_is_logged(self, caplog):
        caplog.set_level("INFO", logger="src.eso_build_o_rama.trial_scanner")
        self.scanner._get_trash_fights(_report("LC", LC_FIGHTS), LC, {11})
        skipped = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Trash: skipping")]
        assert skipped == [
            "Trash: skipping fight 11 'Baron Rize' (45.0s): published for a boss",
            f"Trash: skipping fight 25 '{RUN_UP}' (598.0s): names a listed boss of {LC}",
            f"Trash: skipping fight 27 '{RUN_UP}' (538.0s): names a listed boss of {LC}",
        ]

    def test_trash_wipe_without_difficulty_is_not_trash(self):
        # Fight 16 has no difficulty and lies between the bosses, but kill=False
        trash = self.scanner._get_trash_fights(_report("LC", LC_FIGHTS), LC)
        assert 16 not in _ids(trash)

    def test_normal_trial_trash_is_unchanged(self):
        assert _ids(self.scanner._get_trash_fights(_report("RG", RG_FIGHTS), "Rockgrove")) == RG_TRASH

    def test_other_trial_fight_named_after_a_listed_boss_is_still_trash(self, caplog):
        # The name rule is Lucent Citadel only: Sanctum Ophidia's long fight 9
        # named "Ozara" and composite "Ozara / Stonebreaker" stay trash.
        caplog.set_level("INFO", logger="src.eso_build_o_rama.trial_scanner")
        assert TrialScanner._names_listed_boss("Ozara", ["Ozara"])  # would match in LC
        trash = self.scanner._get_trash_fights(_report("SO", SO_FIGHTS), SO, {2, 5, 10, 12})
        assert _ids(trash) == SO_TRASH
        assert not [r for r in caplog.records if r.getMessage().startswith("Trash: skipping")]

    def test_other_trial_still_skips_a_fight_published_for_a_boss(self):
        # The fight-id rule applies in every trial
        trash = self.scanner._get_trash_fights(_report("SO", SO_FIGHTS), SO, {9})
        assert _ids(trash) == [11, 3, 7]

    def test_normal_trial_with_its_boss_fights_excluded_is_unchanged(self):
        published = {2, 4, 6, 8, 11}
        trash = self.scanner._get_trash_fights(_report("RG", RG_FIGHTS), "Rockgrove", published)
        assert _ids(trash) == RG_TRASH

    @pytest.mark.parametrize("name, expected", [
        (RUN_UP, True),
        ("Defense Prism / Baron Rize", True),
        ("Baron Rize / Defense Prism", True),
        ("Baron Rize / Defense Prism / Arcane Knot", True),  # listed boss only in the middle
        ("Xoryn", True),
        ("Zilyesset / Count Ryelaz", True),
        ("Baron Rize", False),
        ("Arcane Knot", False),
        ("Defense Prisms", False),
        ("Xoryn's Echo / Baron Rize", False),
        ("", False),
        (None, False),
    ])
    def test_names_listed_boss_matches_whole_parts_only(self, name, expected):
        bosses = ["Zilyesset / Count Ryelaz", "Cavot Agnan", "Orphic Shattered Shard",
                  "Defense Prism", "Xoryn"]
        assert TrialScanner._names_listed_boss(name, bosses) is expected


class TestSelectRepresentativeTrashFights:
    """Up to two fights per report: the median-length one and the longest."""

    def setup_method(self):
        self.scanner = TrialScanner(api_client=object())

    def test_lucent_citadel_picks_real_pulls_not_the_run_up(self):
        trash = self.scanner._get_trash_fights(_report("LC", LC_FIGHTS), LC)
        selected = self.scanner._select_representative_trash_fights(trash)
        # Durations 22, 31, 45, 58, 77 s: median is 45 s (fight 11), longest 77 s (fight 15)
        assert _ids(selected) == [11, 15]

    def test_sanctum_ophidia_keeps_its_long_ozara_named_fight(self):
        trash = self.scanner._get_trash_fights(_report("SO", SO_FIGHTS), SO)
        # Durations 33, 40, 61, 322.7 s: median index 2 is 61 s (fight 7), longest fight 9
        assert _ids(self.scanner._select_representative_trash_fights(trash)) == [7, 9]

    def test_normal_trial_picks_median_and_longest(self):
        trash = self.scanner._get_trash_fights(_report("RG", RG_FIGHTS), "Rockgrove")
        # Durations 18, 35, 64, 71 s: median index 2 is 64 s (fight 5), longest 71 s (fight 7)
        assert _ids(self.scanner._select_representative_trash_fights(trash)) == [5, 7]

    def test_one_or_two_fights(self):
        one = [{"id": 3, "duration": 10_000}]
        two = [{"id": 3, "duration": 10_000}, {"id": 5, "duration": 20_000}]
        select = self.scanner._select_representative_trash_fights
        assert _ids(select([])) == []
        assert _ids(select(one)) == [3]
        # Median index 1 is the longest: one fight, not the same fight twice
        assert _ids(select(two)) == [5]


# --------------------------------------------------------------------------
# The whole scan loop: a (report, fight) is published as a boss or as trash
# --------------------------------------------------------------------------

class _ScanClient:
    def __init__(self, reports, zone_id, trial, encounters):
        self.reports = {r["code"]: r for r in reports}
        self.zone = {"id": zone_id, "name": trial, "encounters": encounters}

    async def get_zones(self):
        return [self.zone]

    async def get_top_logs(self, zone_id, encounter_id=None, limit=12):
        return [{"code": code} for code in self.reports]

    async def get_report(self, code):
        return self.reports[code]

    async def get_report_table(self, **kwargs):
        return {"data": {}}


def _dps(code, fight_id):
    return [PlayerBuild(
        character_name=f"P{fight_id}", player_name=f"@P{fight_id}", player_id=1, source_id=1,
        class_name="Arcanist", role="dps", dps=100_000.0, report_code=code, fight_id=fight_id,
        subclasses=["Herald", "Ardent", "Assassination"],
        sets_equipped={"Perfected Slivers of the Null Arca": 5, "Corpseburster": 5},
        gear=[GearPiece(slot="head", set_name="Corpseburster")],
        abilities_bar1=[Ability(ability_name="Fatecarver")],
    )]


def _scan(reports, zone_id, trial, encounters, empty_fights=()):
    scanner = TrialScanner(api_client=_ScanClient(reports, zone_id, trial, encounters))

    def parse(report_data, table_data, fight_id, **kwargs):
        return [] if fight_id in empty_fights else _dps(report_data["code"], fight_id)

    scanner.data_parser.parse_report_data = parse
    return asyncio.run(scanner.scan_all_trials([{"id": zone_id, "name": trial}]))[trial]


def _published(reports):
    """{(report, fight): [names it is published under]}"""
    out = {}
    for r in reports:
        out.setdefault((r.report_code, r.fight_id), []).append(r.boss_name)
    return out


class TestScanLoop:

    def test_lucent_citadel_own_defense_prism_kill(self):
        published = _published(_scan([_report("LC", LC_FIGHTS)], LC_ZONE, LC, LC_ENCOUNTERS))
        assert published[("LC", 24)] == ["Defense Prism"]
        assert sorted(k[1] for k, v in published.items() if v == ["Trash Builds"]) == [11, 15]
        assert all(len(v) == 1 for v in published.values())

    def test_run_up_standing_in_as_defense_prism_is_not_also_trash(self):
        # The own Defense Prism kill gives no players: the run-up before the
        # Xoryn kill (fight 27) is published as Defense Prism, and only as that.
        # (Live U51 ZKjcXrnL6GhB73Mv fight 49 was published as both.)
        published = _published(_scan([_report("LC", ONE_RUN_UP)], LC_ZONE, LC, LC_ENCOUNTERS,
                                      empty_fights={24}))
        assert published[("LC", 27)] == ["Defense Prism"]
        assert ("LC", 24) not in published
        assert sorted(k[1] for k, v in published.items() if v == ["Trash Builds"]) == [11, 15]
        assert all(len(v) == 1 for v in published.values())

    def test_published_boss_fight_is_not_trash_even_without_the_name_rule(self, monkeypatch):
        # The fight ids the report published for bosses keep the run-up out of
        # trash on their own, whatever ESO Logs names it.
        monkeypatch.setattr(TrialScanner, "_names_listed_boss", staticmethod(lambda name, bosses: False))
        published = _published(_scan([_report("LC", ONE_RUN_UP)], LC_ZONE, LC, LC_ENCOUNTERS,
                                      empty_fights={24}))
        assert published[("LC", 27)] == ["Defense Prism"]
        assert all(len(v) == 1 for v in published.values())

    def test_sanctum_ophidia_ozara_named_trash_published_as_trash(self):
        encounters = [{"id": i, "name": n} for i, n in enumerate(
            ["Possessed Mantikora", "Stonebreaker", "Ozara", "The Serpent"], 1)]
        published = _published(_scan([_report("SO", SO_FIGHTS)], 3, SO, encounters))
        assert published[("SO", 9)] == ["Trash Builds"]
        assert published[("SO", 10)] == ["Ozara"]
        assert sorted(k[1] for k, v in published.items() if v == ["Trash Builds"]) == [7, 9]
        assert all(len(v) == 1 for v in published.values())

    def test_normal_trial_trash_unchanged(self):
        encounters = [{"id": i, "name": n} for i, n in enumerate(
            ["Basks-In-Snakes", "Oaxiltso", "Flame-Herald Bahsei", "Ash Titan", "Xalvakka"], 1)]
        published = _published(_scan([_report("RG", RG_FIGHTS)], 15, "Rockgrove", encounters))
        assert sorted(k[1] for k, v in published.items() if v == ["Trash Builds"]) == [5, 7]
        assert published[("RG", 11)] == ["Xalvakka"]
        assert all(len(v) == 1 for v in published.values())
