"""
Regression tests for three scan-pipeline bugs, with synthetic data (no API calls).

- Lucent Citadel's Xoryn kill is published as "Defense Prism" (from the fight
  just before it, the run-up ESO Logs names "Xoryn / Defense Prism / Baron
  Rize"). "Defense Prism" is also listed in trial_bosses.json, so a report with
  its own Defense Prism kill gave two Defense Prism fights. The report's own
  kill now wins; the run-up stands in only when that kill gives nothing.
- The healer/tank role fallback took reports in reverse report-code order,
  stopped at the first report with the boss even when it had nobody in the
  role, took the first two players in report order, and listed every set with
  2+ pieces.
- A build's best (model) player was its highest-DPS player for every role,
  while healer and tank rows show HPS and CPM.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.eso_build_o_rama.build_analyzer import BuildAnalyzer
from src.eso_build_o_rama.models import (
    Ability, CommonBuild, GearPiece, PlayerBuild, TrialReport, role_rank_key, select_best_player,
)
from src.eso_build_o_rama.trial_scanner import TrialScanner


def _player(name, role, report="R1", dps=5000.0, hps=0.0, cpm=0.0, sets=None, fight=3, source=1,
            subclasses=None):
    return PlayerBuild(
        character_name=name, player_name="@" + name, player_id=source, source_id=source,
        class_name="Templar", role=role, dps=dps, healing=hps, crowd_control=cpm,
        report_code=report, fight_id=fight, fight_start_time=100, fight_end_time=200,
        subclasses=list(subclasses or ["Spear", "Dawn", "Resto"]),
        sets_equipped=dict(sets or {"Spell Power Cure": 5, "Jorvuld's Guidance": 5}),
        gear=[GearPiece(slot="head", set_name="Spell Power Cure")],
        abilities_bar1=[Ability(ability_name="Breath of Life")],
    )


# --------------------------------------------------------------------------
# Lucent Citadel: one Defense Prism fight per report
# --------------------------------------------------------------------------

LC = "Lucent Citadel"
LC_ZONE = 18
API_ENCOUNTERS = [
    {"id": 58, "name": "Count Ryelaz and Zilyesset"},
    {"id": 59, "name": "Orphic Shattered Shard"},
    {"id": 60, "name": "Xoryn"},
]
RUN_UP = "Xoryn / Defense Prism / Baron Rize"  # ESO Logs' name for the fight before the Xoryn kill


def _fight(fight_id, name, start, seconds, difficulty=122, kill=True):
    fight = {"id": fight_id, "name": name, "startTime": start, "endTime": start + seconds * 1000,
             "kill": kill}
    if difficulty:
        fight["difficulty"] = difficulty
    return fight


# As in live U51 reports: the Defense Prism kill (12, with a difficulty), then
# the longer run-up without a difficulty (29), then the Xoryn kill (30).
BOTH = {"code": "BothXorynAndPrism", "fights": [
    _fight(5, "Orphic Shattered Shard", 0, 200),
    _fight(12, "Defense Prism / Baron Rize", 300_000, 60),
    _fight(29, RUN_UP, 900_000, 300, difficulty=None),
    _fight(30, "Xoryn", 1_300_000, 100),
]}
# A report with a Defense Prism kill but no Xoryn kill
ONLY_PRISM = {"code": "OnlyPrismNoXoryn", "fights": [
    _fight(8, "Defense Prism", 100_000, 250),
    _fight(9, "Xoryn", 400_000, 90, kill=False),
]}
# A report with a Xoryn kill but no Defense Prism kill
ONLY_XORYN = {"code": "OnlyXorynNoPrism", "fights": [
    _fight(19, RUN_UP, 100_000, 320, difficulty=None),
    _fight(20, "Xoryn", 450_000, 95),
]}


class _ScanClient:
    """The API calls scan_all_trials and get_publishable_builds make, answered
    from synthetic reports. get_top_logs returns the reports in the order given."""

    def __init__(self, reports, encounters):
        self.reports = {r["code"]: r for r in reports}
        self.encounters = encounters

    async def get_zones(self):
        return [{"id": LC_ZONE, "name": LC, "encounters": self.encounters}]

    async def get_top_logs(self, zone_id, encounter_id=None, limit=12):
        return [{"code": code} for code in self.reports]

    async def get_report(self, code):
        return self.reports[code]

    async def get_report_table(self, **kwargs):
        return {"data": {}}

    async def get_player_buffs_table(self, **kwargs):
        return {"auras": []}


def _one_dps(code, fight_id):
    return [_player(f"P{fight_id}", "dps", report=code, fight=fight_id)]


def _scan(reports, encounters=API_ENCOUNTERS, players=_one_dps):
    """scan_all_trials over synthetic reports; players(code, fight_id) stands in
    for the players ESO Logs' tables would give for a fight."""
    scanner = TrialScanner(api_client=_ScanClient(reports, encounters))

    def parse(report_data, table_data, fight_id, **kwargs):
        return players(report_data["code"], fight_id)

    scanner.data_parser.parse_report_data = parse
    return scanner, asyncio.run(scanner.scan_all_trials([{"id": LC_ZONE, "name": LC}]))


def _scan_lc(reports, encounters=API_ENCOUNTERS, players=_one_dps):
    return _scan(reports, encounters, players)[1][LC]


def _boss_fights(reports, boss):
    return sorted((r.report_code, r.fight_id) for r in reports if r.boss_name == boss)


class TestDefensePrismOncePerReport:

    def test_own_defense_prism_kill_wins_over_the_xoryn_run_up(self):
        reports = _scan_lc([BOTH])
        assert _boss_fights(reports, "Defense Prism") == [("BothXorynAndPrism", 12)]
        assert _boss_fights(reports, "Xoryn") == []
        assert _boss_fights(reports, "Orphic Shattered Shard") == [("BothXorynAndPrism", 5)]

    def test_report_without_xoryn_kill_keeps_its_defense_prism(self):
        assert _boss_fights(_scan_lc([ONLY_PRISM]), "Defense Prism") == [("OnlyPrismNoXoryn", 8)]

    def test_report_with_only_xoryn_kill_publishes_the_run_up(self):
        reports = _scan_lc([ONLY_XORYN])
        assert _boss_fights(reports, "Defense Prism") == [("OnlyXorynNoPrism", 19)]
        assert _boss_fights(reports, "Xoryn") == []

    def test_run_up_stands_in_when_the_own_kill_gives_no_players(self):
        def players(code, fight_id):
            return [] if fight_id == 12 else _one_dps(code, fight_id)

        assert _boss_fights(_scan_lc([BOTH], players=players), "Defense Prism") == [
            ("BothXorynAndPrism", 29)]

    def test_all_reports_together(self):
        reports = _scan_lc([BOTH, ONLY_PRISM, ONLY_XORYN])
        assert _boss_fights(reports, "Defense Prism") == [
            ("BothXorynAndPrism", 12), ("OnlyPrismNoXoryn", 8), ("OnlyXorynNoPrism", 19)]

    @pytest.mark.parametrize("encounters", [
        [{"id": 59, "name": "Orphic Shattered Shard"}],  # both names from trial_bosses.json
        API_ENCOUNTERS[:2] + [{"id": 61, "name": "Defense Prism"}, API_ENCOUNTERS[2]],
        API_ENCOUNTERS + [{"id": 61, "name": "Defense Prism"}],
    ], ids=["xoryn-not-an-api-encounter", "prism-api-encounter-before-xoryn",
            "prism-api-encounter-after-xoryn"])
    def test_one_defense_prism_fight_whichever_list_names_the_bosses(self, encounters):
        reports = _scan_lc([BOTH], encounters=encounters)
        assert _boss_fights(reports, "Defense Prism") == [("BothXorynAndPrism", 12)]

    def test_xoryn_wipe_before_the_kill_is_not_published(self):
        wipe_then_kill = [
            _fight(41, "Xoryn", 900_000, 60, kill=False),
            _fight(42, "Xoryn", 1_000_000, 100),
        ]
        with_prism = {"code": "PrismThenWipe", "fights": [
            _fight(10, "Defense Prism", 100_000, 80)] + wipe_then_kill}
        reports = _scan_lc([with_prism])
        assert _boss_fights(reports, "Defense Prism") == [("PrismThenWipe", 10)]

        # No Defense Prism kill and no run-up: the Xoryn kill stays a Xoryn fight
        reports = _scan_lc([{"code": "WipeThenKill", "fights": wipe_then_kill}])
        assert _boss_fights(reports, "Defense Prism") == []
        assert _boss_fights(reports, "Xoryn") == [("WipeThenKill", 42)]


# --------------------------------------------------------------------------
# Best (model) player: the top player of the build's role by its own metric
# --------------------------------------------------------------------------

ROLE_METRICS = pytest.mark.parametrize("role, metric", [("healer", "hps"), ("tank", "cpm")])


class TestSelectBestPlayer:

    def test_healers_by_hps(self):
        dps_heavy = _player("Striker", "healer", dps=15_000, hps=20_000)
        mender = _player("Mender", "healer", dps=3_000, hps=60_000)
        assert select_best_player([dps_heavy, mender]) is mender

    def test_tanks_by_cpm(self):
        hitter = _player("Hitter", "tank", dps=9_000, cpm=30.0)
        taunter = _player("Taunter", "tank", dps=4_000, cpm=80.0)
        assert select_best_player([hitter, taunter]) is taunter

    def test_dps_by_dps(self):
        low = _player("Low", "dps", dps=80_000, hps=9_000)
        high = _player("High", "dps", dps=110_000, hps=1_000)
        assert select_best_player([low, high]) is high

    def test_role_is_the_highest_dps_players_role(self):
        # 2 DPS and 1 tank; the tank has the highest DPS, so (as before) this is
        # a tank build, and its only tank is the model.
        tank = _player("Tank", "tank", dps=120_000, cpm=40.0)
        dps = [_player(f"D{i}", "dps", dps=100_000 + i) for i in range(2)]
        assert select_best_player(dps + [tank]) is tank
        # A healer with huge HPS does not take over a DPS build
        healer = _player("Healer", "healer", dps=2_000, hps=90_000)
        assert select_best_player(dps + [healer]) is dps[1]

    def test_ties_break_on_dps_then_name(self):
        a = _player("Bandage", "healer", dps=4_000, hps=30_000)
        b = _player("Alder", "healer", dps=4_000, hps=30_000)
        c = _player("Zed", "healer", dps=6_000, hps=30_000)
        assert select_best_player([a, b]) is b
        assert select_best_player([b, a]) is b
        assert select_best_player([a, b, c]) is c
        assert sorted([a, b, c], key=role_rank_key) == [c, b, a]

    def test_missing_role_metric_ranks_last(self):
        no_hps = _player("Ghost", "healer", dps=50_000, hps=0.0)
        mender = _player("Mender", "healer", dps=3_000, hps=20_000)
        assert sorted([no_hps, mender], key=role_rank_key) == [mender, no_hps]

    def test_empty_and_dps_untouched(self):
        assert select_best_player([]) is None
        players = [_player("A", "healer", dps=1_234.5, hps=10), _player("B", "healer", dps=99.5, hps=20)]
        select_best_player(players)
        assert [p.dps for p in players] == [1_234.5, 99.5]

    @ROLE_METRICS
    def test_analyzer_build_uses_the_top_player_of_the_role(self, role, metric):
        analyzer = BuildAnalyzer()
        striker = _player("Striker", role, dps=15_000, sets={"Spell Power Cure": 5, "Jorvuld's Guidance": 5},
                          **{metric: 20})
        model = _player("Model", role, dps=3_000, **{metric: 60},
                        sets={"Jorvuld's Guidance": 5, "Spell Power Cure": 5, "Nazaray": 2})
        report = TrialReport(trial_name="Rockgrove", boss_name="Oaxiltso", fight_id=3,
                             report_code="R1", all_players=[striker, model])
        (build,) = analyzer.analyze_trial_report(report).common_builds
        assert build.best_player is model
        assert build.sets == ["Jorvuld's Guidance", "Spell Power Cure"]
        assert (striker.dps, model.dps) == (15_000, 3_000)


class _BuffsClient:
    def __init__(self):
        self.calls = []

    async def get_player_buffs_table(self, **kwargs):
        self.calls.append(kwargs)
        return {"auras": []}


def _instance(player, trial="Rockgrove", boss="Oaxiltso", slug="dawn-resto-spear-a-b"):
    report = TrialReport(trial_name=trial, boss_name=boss, fight_id=player.fight_id,
                         report_code=player.report_code, all_players=[player],
                         fight_start_time=100, fight_end_time=200, update_version="u51")
    report.common_builds = [CommonBuild(
        build_slug=slug, subclasses=list(player.subclasses), sets=["A", "B"], count=1,
        report_count=1, best_player=player, all_players=[player], trial_name=trial,
        boss_name=boss, fight_id=player.fight_id, report_code=player.report_code)]
    return report


class TestConsolidatedBestPlayer:

    @ROLE_METRICS
    def test_consolidation_and_mundus_query_follow_the_top_player(self, role, metric):
        striker = _player("Striker", role, report="ReportA", fight=4, source=7, dps=15_000,
                          **{metric: 20})
        model = _player("Model", role, report="ReportB", fight=9, source=3, dps=3_000,
                        **{metric: 60})
        client = _BuffsClient()
        scanner = TrialScanner(api_client=client)

        builds = asyncio.run(scanner.get_publishable_builds(
            {"Rockgrove": [_instance(striker), _instance(model)]}))

        (build,) = [b for b in builds if b.build_slug == "dawn-resto-spear-a-b"]
        assert build.best_player is model
        assert build.count == 2 and build.report_code == "ReportA"  # build context: first instance
        (call,) = client.calls
        assert (call["report_code"], call["fight_ids"], call["source_id"]) == ("ReportB", [9], 3)
        assert (striker.dps, model.dps) == (15_000, 3_000)

    def test_top_builds_shows_the_top_healer(self):
        weak = _player("Weak", "healer", report="R1", hps=30_000)
        strong = _player("Strong", "healer", report="R2", hps=70_000)
        builds = [
            CommonBuild(build_slug="s", best_player=weak, all_players=[weak], count=2,
                        trial_name="Rockgrove", boss_name="Oaxiltso"),
            CommonBuild(build_slug="s", best_player=strong, all_players=[strong], count=2,
                        trial_name="Dreadsail Reef", boss_name="Bow Breaker"),
        ]
        top = BuildAnalyzer().aggregate_builds_across_trials(builds)
        assert top["healer"][0].best_player is strong

    def test_top_builds_ranks_like_select_best_player(self):
        # A healer without HPS does not win on DPS; HPS ties go to the higher DPS
        # whatever the input order
        ghost = _player("Ghost", "healer", report="R1", dps=50_000, hps=0.0)
        mender = _player("Mender", "healer", report="R2", dps=2_000, hps=40_000)
        striker = _player("Striker", "healer", report="R3", dps=9_000, hps=40_000)
        trials = ["Rockgrove", "Dreadsail Reef", "Sanity's Edge"]
        for order in ([ghost, mender, striker], [striker, mender, ghost]):
            builds = [CommonBuild(build_slug="s", best_player=p, all_players=[p], count=2,
                                  trial_name=trial, boss_name="Boss")
                      for p, trial in zip(order, trials)]
            top = BuildAnalyzer().aggregate_builds_across_trials(builds)
            assert top["healer"][0].best_player is striker


# --------------------------------------------------------------------------
# Healer/tank role fallback
# --------------------------------------------------------------------------

DSR, SAIL = "Dreadsail Reef", "Sail Ripper"


def _fight_report(code, players, boss=SAIL):
    for p in players:
        p.report_code = code
    return TrialReport(trial_name=DSR, boss_name=boss, fight_id=3, report_code=code,
                       all_players=players, fight_start_time=100, fight_end_time=200,
                       update_version="u51")


def _published_dps(boss=SAIL, slug="dps-build", trial=DSR):
    dps = _player("Dps", "dps", report="zzRankOne", dps=100_000)
    return CommonBuild(build_slug=slug, best_player=dps, all_players=[dps], count=5,
                       trial_name=trial, boss_name=boss)


def _fallback(all_reports, published):
    scanner = TrialScanner(api_client=object())
    builds = asyncio.run(scanner._apply_role_fallback(all_reports, published))
    return [b for b in builds if b.count == 1]


def _by_role(builds, role):
    return [(b.best_player.character_name, b.report_code) for b in builds if b.best_player.role == role]


class TestRoleFallback:

    def _reports(self):
        # Leaderboard order: rank 1 has no tank. The codes sort the other way
        # round, which is the order the old code used.
        rank1 = _fight_report("zzRankOne", [
            _player("Bandage", "healer", dps=4_000, hps=30_000, subclasses=["Spear", "Dawn", "Herald"]),
            _player("Mender", "healer", dps=3_000, hps=50_000),
            _player("Alder", "healer", dps=4_000, hps=30_000, subclasses=["Spear", "Dawn", "Assassin"]),
            _player("Dps", "dps", dps=100_000),
        ])
        rank2 = _fight_report("aaRankTwo", [
            _player("Hitter", "tank", dps=9_000, cpm=30.0, subclasses=["Earthen", "Soldier", "Draconic"]),
            _player("Taunter", "tank", dps=4_000, cpm=80.0, subclasses=["Earthen", "Soldier", "Fighters"]),
        ])
        rank3 = _fight_report("mmRankThree", [
            _player("Better", "tank", dps=5_000, cpm=99.0, subclasses=["Earthen", "Soldier", "Undaunted"]),
            _player("Also", "tank", dps=5_000, cpm=98.0, subclasses=["Earthen", "Soldier", "Mages"]),
        ])
        return {DSR: [rank1, rank2, rank3]}

    def test_highest_ranked_report_with_the_role(self):
        fallbacks = _fallback(self._reports(), [_published_dps()])
        assert _by_role(fallbacks, "tank") == [("Taunter", "aaRankTwo"), ("Hitter", "aaRankTwo")]

    def test_up_to_two_players_by_role_metric_with_ties(self):
        fallbacks = _fallback(self._reports(), [_published_dps()])
        # Mender has the most HPS; Alder and Bandage tie on HPS and DPS, Alder by name
        assert _by_role(fallbacks, "healer") == [("Mender", "zzRankOne"), ("Alder", "zzRankOne")]

    def test_no_report_with_the_role_gives_no_fallback(self):
        reports = {DSR: [_fight_report("zzRankOne", [_player("Dps", "dps", dps=100_000)])]}
        assert _fallback(reports, [_published_dps()]) == []

    def test_other_bosses_reports_are_not_used(self):
        reports = {DSR: [_fight_report("zzRankOne", [_player("Taunter", "tank", cpm=80.0)],
                                       boss="Bow Breaker")]}
        assert _by_role(_fallback(reports, [_published_dps()]), "tank") == []

    def test_builds_the_fight_already_lists_are_skipped(self):
        # The top healer's build is also a published DPS build of this fight (the
        # DPS build counts them), so its page exists: they are skipped. Twin has
        # the same build as Mender, who is stronger, so Alder is the second.
        corpse = _player("Corpse", "healer", hps=60_000, subclasses=["Bone", "Grave", "Living"])
        twin = _player("Twin", "healer", hps=49_000)
        reports = self._reports()
        reports[DSR][0].all_players.extend([corpse, twin])
        published = _published_dps(slug=corpse.get_build_slug())
        fallbacks = _fallback(reports, [published])
        assert _by_role(fallbacks, "healer") == [("Mender", "zzRankOne"), ("Alder", "zzRankOne")]
        assert len({b.build_slug for b in fallbacks} | {published.build_slug}) == len(fallbacks) + 1

        # When every player of the role in the best report is listed, the next report is used
        listed = {DSR: [
            _fight_report("zzRankOne", [_player("Taunter", "tank", cpm=80.0, subclasses=["Bone", "Grave", "Living"])]),
            _fight_report("aaRankTwo", [_player("Hitter", "tank", cpm=30.0)]),
        ]}
        assert _by_role(_fallback(listed, [published]), "tank") == [("Hitter", "aaRankTwo")]

    def test_sets_follow_the_normal_build_rule(self):
        # Only one set with 4+ pieces: a normal build lists just that set.
        tank = _player("Taunter", "tank", cpm=80.0,
                       sets={"Pearlescent Ward": 5, "Nazaray": 3, "Lucent Echoes": 2},
                       subclasses=["Earthen", "Draconic", "Soldier"])
        reports = {DSR: [_fight_report("zzRankOne", [tank])]}
        (fallback,) = [b for b in _fallback(reports, [_published_dps()]) if b.best_player is tank]
        assert fallback.sets == ["Pearlescent Ward"]
        assert fallback.build_slug == "draconic-earthen-soldier-pearlescent-ward-unknown"

        normal = BuildAnalyzer().analyze_trial_report(
            TrialReport(trial_name=DSR, boss_name=SAIL, report_code="x", all_players=[tank]))
        (build,) = normal.common_builds
        assert (build.build_slug, build.sets) == (fallback.build_slug, fallback.sets)

    def test_three_full_sets_list_the_two_the_slug_names(self):
        healer = _player("Mender", "healer", hps=50_000,
                         sets={"Spell Power Cure": 5, "Jorvuld's Guidance": 4, "Pillager's Profit": 4})
        reports = {DSR: [_fight_report("zzRankOne", [healer])]}
        (fallback,) = [b for b in _fallback(reports, [_published_dps()]) if b.best_player is healer]
        assert len(fallback.sets) == 2
        assert BuildAnalyzer.signature_sets(healer) == fallback.sets
        for set_name in fallback.sets:
            assert set_name.lower().replace("'", "").replace(" ", "-") in fallback.build_slug

        normal = BuildAnalyzer().analyze_trial_report(
            TrialReport(trial_name=DSR, boss_name=SAIL, report_code="x", all_players=[healer]))
        (build,) = normal.common_builds
        assert (build.build_slug, build.sets) == (fallback.build_slug, fallback.sets)

    def test_trash_support_fallbacks_are_still_discarded(self):
        tank = _player("Taunter", "tank", report="zzRankOne", cpm=80.0)
        dps = [_player(f"D{i}", "dps", report="zzRankOne", dps=90_000 + i, source=10 + i)
               for i in range(5)]
        report = _fight_report("zzRankOne", dps + [tank], boss="Trash Builds")
        BuildAnalyzer().analyze_trial_report(report)
        scanner = TrialScanner(api_client=_BuffsClient())
        builds = asyncio.run(scanner.get_publishable_builds({DSR: [report]}))
        assert builds and {b.best_player.role for b in builds} == {"dps"}

    def test_fallback_follows_the_leaderboard_order_of_a_real_scan(self):
        # get_top_logs order differs from both sorted and reverse-sorted code
        # order. Rank 1 has no tank; ranks 2 and 3 each have one.
        codes = ["bbRank1", "zzRank2", "aaRank3"]
        reports = [{"code": code, "fights": [_fight(7, "Orphic Shattered Shard", 0, 200)]}
                   for code in codes]
        tanks = {"zzRank2": ["Earthen", "Soldier", "Draconic"], "aaRank3": ["Earthen", "Soldier", "Fighters"]}

        def players(code, fight_id):
            roster = [_player(f"D-{code}", "dps", report=code, fight=fight_id, dps=100_000)]
            if code in tanks:
                roster.append(_player(f"T-{code}", "tank", report=code, fight=fight_id, cpm=80.0,
                                      subclasses=tanks[code], source=2))
            return roster

        scanner, all_reports = _scan(reports, encounters=[{"id": 59, "name": "Orphic Shattered Shard"}],
                                     players=players)
        assert [r.report_code for r in all_reports[LC]] == codes
        builds = asyncio.run(scanner.get_publishable_builds(all_reports))
        assert _by_role([b for b in builds if b.count == 1], "tank") == [("T-zzRank2", "zzRank2")]
