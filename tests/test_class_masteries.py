"""
Class Mastery detection and the per-player Buffs query (beads nww.3 / n76).

The scanner already makes one source-filtered Buffs query per best player to
find the mundus. Always-on Class Mastery passives show up in the same table at
~100% uptime, so they are read from it at no extra API cost.

That query used the consolidated build's report_code / fight_id, which come
from the FIRST instance of the build group, together with the BEST player's
source id. When the best player came from another report, the query named a
different player (or nobody) and the mundus came back empty or wrong. The
query must use the best player's own report, fight and fight window.

Fixtures in tests/fixtures/class_masteries/ are trimmed live ESO Logs Buffs
tables (the table's ``data`` dict) captured by the analysis probe.
"""
import asyncio
import copy
import json
import logging
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.eso_build_o_rama.api_client import ESOLogsAPIClient
from src.eso_build_o_rama.data_store import DataStore
from src.eso_build_o_rama.models import (
    Ability, CommonBuild, GearPiece, PlayerBuild, TrialReport,
)
from src.eso_build_o_rama.trial_scanner import (
    MAX_CLASS_MASTERIES, TrialScanner, class_masteries_from_buffs,
)

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "class_masteries")

NB_MASTERIES = ["Above and Beyond", "An Eye for Exploitation"]

# Report codes and fights from the probe
HKBF = "HkbfRrJdKPL4mWTZ"        # Sanctum Ophidia, The Serpent = fight 17
WRONG = "P4nBcKJdY81mGZqw"       # the report the old code queried for Ronno
RONNO_OWN = "82MNAaXn69BqRvDw"   # Ronno's own report, fight 6, source 9


def _fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(scope="module")
def scanner():
    # The scanner loads the repo's game data bundle (data/game/u51) for both
    # skill-line detection and the mastery passive ids. No network client.
    s = TrialScanner(api_client=object())
    if s.game_data is None:
        pytest.skip("no game data bundle imported")
    return s


class _StubBuffsClient:
    """Answers get_player_buffs_table from {(report, fight, source): table}.

    Anything else gets the empty table ESO Logs returns for a source id that
    names nobody in that fight. Every call is recorded.
    """

    def __init__(self, tables=None):
        self.tables = tables or {}
        self.calls = []

    async def get_player_buffs_table(self, **kwargs):
        self.calls.append(kwargs)
        key = (kwargs["report_code"], tuple(kwargs["fight_ids"]), kwargs["source_id"])
        value = self.tables.get(key, _fixture("buffs_wrong_report_empty.json"))
        if isinstance(value, Exception):
            raise value
        return copy.deepcopy(value)


def _scanner_with(tables=None):
    client = _StubBuffsClient(tables)
    return TrialScanner(api_client=client), client


def _player(name, report, fight, source, dps, cls="Nightblade", window=None, **kw):
    start, end = window if window else (None, None)
    return PlayerBuild(
        character_name=name, player_name=kw.pop("handle", "@" + name.replace(" ", "")),
        player_id=source, source_id=source, class_name=cls, role=kw.pop("role", "dps"),
        dps=dps, report_code=report, fight_id=fight,
        fight_start_time=start, fight_end_time=end,
        subclasses=kw.pop("subclasses", ["Ass", "Siphon", "Shadow"]),
        **kw,
    )


def _build(best, boss="The Serpent", report=None, fight=None, window=(0, 0), players=None,
           slug="ass-shadow-siphon-perfected-slivers-of-the-null-arca-savage-werewolf"):
    return CommonBuild(
        build_slug=slug, subclasses=list(best.subclasses),
        subclasses_padded=list(best.subclasses_padded), sets=["A", "B"],
        count=len(players or [best]), report_count=1, best_player=best,
        all_players=players or [best], trial_name="Sanctum Ophidia", boss_name=boss,
        fight_id=fight if fight is not None else best.fight_id,
        report_code=report if report is not None else best.report_code,
        fight_start_time=window[0], fight_end_time=window[1],
    )


# --------------------------------------------------------------------------
# Reading masteries from one Buffs table
# --------------------------------------------------------------------------

class TestMasteriesFromBuffs:

    def test_bundle_has_five_passives_per_class(self, scanner):
        for cls in ["Nightblade", "DragonKnight", "Sorcerer", "Templar", "Warden", "Necromancer", "Arcanist"]:
            passives = scanner._mastery_passives(cls)
            assert passives is not None and len(passives) == 5, cls
        assert scanner._mastery_passives("Nightblade")[263605] == "Above and Beyond"
        assert scanner._mastery_passives("Nightblade")[263604] == "An Eye for Exploitation"
        assert scanner._mastery_passives("Unknown") is None

    def test_pure_nightblade_passives_at_full_uptime(self, scanner):
        table = _fixture("buffs_pure_nightblade.json")
        assert class_masteries_from_buffs(table, scanner._mastery_passives("Nightblade")) == NB_MASTERIES
        assert ESOLogsAPIClient.mundus_from_auras(table["auras"]) == "The Thief"

    def test_arcanist_with_only_proc_effects_is_checked_and_empty(self, scanner):
        # 263411 Unbound Potential / 263369 Abyssal Emergence are proc EFFECT
        # ids (not in the bundle); the group buffs belong to other classes.
        table = _fixture("buffs_arcanist_procs_only.json")
        assert class_masteries_from_buffs(table, scanner._mastery_passives("Arcanist")) == []
        assert ESOLogsAPIClient.mundus_from_auras(table["auras"]) == "The Thief"

    def test_subclassed_player_has_none(self, scanner):
        table = _fixture("buffs_subclassed_arcanist.json")
        assert class_masteries_from_buffs(table, scanner._mastery_passives("Arcanist")) == []

    def test_only_the_players_own_class_counts(self, scanner):
        # A Nightblade's passives in the table of a player recorded as Arcanist
        table = _fixture("buffs_pure_nightblade.json")
        assert class_masteries_from_buffs(table, scanner._mastery_passives("Arcanist")) == []

    def test_group_effect_at_full_uptime_is_not_a_passive(self, scanner):
        # Ronno's table has 268274 Calculated Defense (a Sorcerer ally's effect)
        # at 100%; the Sorcerer passive id is 263873, so it must not count.
        table = _fixture("buffs_own_report_ronno.json")
        assert 268274 in {a["guid"] for a in table["auras"]}
        assert class_masteries_from_buffs(table, scanner._mastery_passives("Sorcerer")) == []
        assert class_masteries_from_buffs(table, scanner._mastery_passives("Nightblade")) == NB_MASTERIES

    def test_empty_aura_list_is_not_checked(self, scanner):
        table = _fixture("buffs_wrong_report_empty.json")
        assert table["auras"] == []
        assert class_masteries_from_buffs(table, scanner._mastery_passives("Nightblade")) is None
        assert ESOLogsAPIClient.mundus_from_auras(table["auras"]) is None

    def test_no_table_or_no_game_data_is_not_checked(self, scanner):
        table = _fixture("buffs_pure_nightblade.json")
        assert class_masteries_from_buffs(None, scanner._mastery_passives("Nightblade")) is None
        assert class_masteries_from_buffs(table, None) is None

    def test_scanner_without_game_data_reports_not_checked(self):
        s = TrialScanner(api_client=object())
        s.game_data = None
        s._mastery_passives_by_class = None
        assert s._mastery_passives("Nightblade") is None

    @pytest.mark.parametrize("uptime,expected", [
        (1000, ["Above and Beyond"]),
        (900, ["Above and Beyond"]),
        (899, []),
        (500, []),
    ])
    def test_uptime_threshold_is_ninety_percent_of_the_window(self, uptime, expected):
        table = {"totalTime": 1000, "auras": [
            {"guid": 13975, "totalUptime": 1000, "totalUses": 1},
            {"guid": 263605, "name": "Above and Beyond", "totalUptime": uptime, "totalUses": 2},
        ]}
        assert class_masteries_from_buffs(table, {263605: "Above and Beyond"}) == expected

    def test_window_falls_back_to_table_bounds_then_player_window(self):
        passives = {263605: "Above and Beyond"}
        aura = {"guid": 263605, "totalUptime": 950}
        assert class_masteries_from_buffs({"startTime": 0, "endTime": 1000, "auras": [aura]}, passives) == ["Above and Beyond"]
        assert class_masteries_from_buffs({"auras": [aura]}, passives, fallback_window_ms=1000) == ["Above and Beyond"]
        assert class_masteries_from_buffs({"auras": [aura]}, passives, fallback_window_ms=2000) == []
        assert class_masteries_from_buffs({"auras": [aura]}, passives) is None

    def test_more_than_two_keeps_the_highest_uptime_and_warns(self, caplog):
        passives = {1: "Alpha", 2: "Bravo", 3: "Charlie"}
        table = {"totalTime": 1000, "auras": [
            {"guid": 1, "totalUptime": 920}, {"guid": 2, "totalUptime": 1000},
            {"guid": 3, "totalUptime": 990}, {"guid": 2, "totalUptime": 1000},  # duplicate id
        ]}
        with caplog.at_level(logging.WARNING):
            result = class_masteries_from_buffs(table, passives)
        assert result == ["Bravo", "Charlie"]
        assert len(result) == MAX_CLASS_MASTERIES
        assert "keeping the 2 with the highest uptime" in caplog.text


# --------------------------------------------------------------------------
# The API client split: raw table + mundus parser, get_player_buffs unchanged
# --------------------------------------------------------------------------

class _FakeGraphQLClient:
    def __init__(self, data):
        self.data = data
        self.calls = []

    async def get_report_table(self, **kwargs):
        self.calls.append(kwargs)
        table = {"data": self.data} if self.data is not None else None
        return SimpleNamespace(report_data=SimpleNamespace(report=SimpleNamespace(table=table)))


def _api(data):
    api = object.__new__(ESOLogsAPIClient)  # skip OAuth in __init__
    api.client = _FakeGraphQLClient(data)
    api.min_request_delay = 0
    api.max_retries = 1
    api.retry_delay = 0
    api.last_request_time = 0
    return api


class TestApiClientBuffs:

    def test_table_query_uses_source_fight_and_integer_window(self):
        api = _api(_fixture("buffs_own_report_ronno.json"))
        data = asyncio.run(api.get_player_buffs_table(
            report_code=RONNO_OWN, fight_ids=[6], player_name="Ronno",
            start_time=623598.0, end_time=667267.0, source_id=9))
        assert data["totalTime"] == 43669
        (call,) = api.client.calls
        assert call["code"] == RONNO_OWN
        assert call["fight_i_ds"] == [6]
        assert call["source_id"] == 9
        assert (call["start_time"], call["end_time"]) == (623598, 667267)
        assert call["data_type"] == "Buffs"

    def test_missing_window_is_sent_as_absent(self):
        api = _api(_fixture("buffs_own_report_ronno.json"))
        asyncio.run(api.get_player_buffs_table(
            report_code=RONNO_OWN, fight_ids=[6], player_name="Ronno",
            start_time=None, end_time=None, source_id=9))
        assert api.client.calls[0]["start_time"] is None
        assert api.client.calls[0]["end_time"] is None

    def test_get_player_buffs_still_returns_the_mundus_name(self):
        api = _api(_fixture("buffs_own_report_ronno.json"))
        assert asyncio.run(api.get_player_buffs(
            report_code=RONNO_OWN, fight_ids=[6], player_name="Ronno",
            start_time=0, end_time=0, source_id=9)) == "The Thief"

    def test_no_table_returns_none(self):
        api = _api(None)
        assert asyncio.run(api.get_player_buffs_table(
            report_code=RONNO_OWN, fight_ids=[6], player_name="Ronno",
            start_time=0, end_time=0, source_id=9)) is None
        assert asyncio.run(api.get_player_buffs(
            report_code=RONNO_OWN, fight_ids=[6], player_name="Ronno",
            start_time=0, end_time=0, source_id=9)) is None


# --------------------------------------------------------------------------
# Which report/fight the scanner queries (n76)
# --------------------------------------------------------------------------

RONNO_WINDOW = (623598, 667267)


def _ronno(dps=150_000.0, window=RONNO_WINDOW):
    return _player("Ronno", RONNO_OWN, 6, 9, dps, window=window)


class TestQueriesTheBestPlayersOwnFight:

    def test_best_player_in_another_report_than_the_build(self):
        ronno = _ronno()
        # Build context from the first instance of the group: another report
        build = _build(ronno, boss="Trash Builds", report=WRONG, fight=5, window=(464339, 493552))
        s, client = _scanner_with({(RONNO_OWN, (6,), 9): _fixture("buffs_own_report_ronno.json")})

        asyncio.run(s.fetch_mundus_for_builds([build]))

        (call,) = client.calls
        assert call["report_code"] == RONNO_OWN
        assert call["fight_ids"] == [6]
        assert call["source_id"] == 9
        assert (call["start_time"], call["end_time"]) == RONNO_WINDOW
        assert ronno.mundus == "The Thief"
        assert ronno.class_masteries == NB_MASTERIES

    def test_old_behaviour_would_have_found_nothing(self):
        # The report the old code queried has no auras for source 9 at all.
        s, client = _scanner_with({(RONNO_OWN, (6,), 9): _fixture("buffs_own_report_ronno.json")})
        ronno = _ronno()
        ronno.report_code, ronno.fight_id = WRONG, 5  # pretend the player were in the build's report
        asyncio.run(s.fetch_mundus_for_builds([_build(ronno)]))
        assert client.calls[0]["report_code"] == WRONG
        assert ronno.mundus == ""
        assert ronno.class_masteries is None

    def test_player_without_window_uses_build_window_only_for_the_same_fight(self):
        same = _player("Furry wam", HKBF, 17, 7, 100.0)
        other = _player("Ronno", RONNO_OWN, 6, 9, 100.0)
        assert TrialScanner._buff_query_target(
            _build(same, window=(1320533, 1440088))) == (HKBF, 17, 1320533, 1440088)
        assert TrialScanner._buff_query_target(
            _build(other, report=HKBF, fight=17, window=(1320533, 1440088))) == (RONNO_OWN, 6, None, None)

    def test_player_without_report_code_is_not_queried(self):
        lost = _player("Nobody", "", 0, 3, 100.0)
        s, client = _scanner_with()
        asyncio.run(s.fetch_mundus_for_builds([_build(lost, report=HKBF, fight=17)]))
        assert client.calls == []
        assert lost.mundus == "" and lost.class_masteries is None

    def test_get_publishable_builds_end_to_end(self):
        # Two trash instances of one build: report WRONG first (lower DPS),
        # Ronno's report second (best player). Consolidation keeps the first
        # instance's report on the build; the buff query must not use it.
        slug = "ass-shadow-siphon-perfected-slivers-of-the-null-arca-savage-werewolf"
        other = _player("Someone Else", WRONG, 5, 4, 90_000.0, window=(464339, 493552))
        ronno = _ronno()
        reports = []
        for player, code, fight, window in [(other, WRONG, 5, (464339, 493552)),
                                             (ronno, RONNO_OWN, 6, RONNO_WINDOW)]:
            report = TrialReport(trial_name="Aetherian Archive", boss_name="Trash Builds",
                                 fight_id=fight, report_code=code, all_players=[player],
                                 fight_start_time=window[0], fight_end_time=window[1])
            report.common_builds = [CommonBuild(
                build_slug=slug, subclasses=list(player.subclasses), sets=["A", "B"],
                count=1, report_count=1, best_player=player, all_players=[player],
                trial_name="Aetherian Archive", boss_name="Trash Builds", fight_id=fight,
                report_code=code, fight_start_time=window[0], fight_end_time=window[1])]
            reports.append(report)

        s, client = _scanner_with({(RONNO_OWN, (6,), 9): _fixture("buffs_own_report_ronno.json")})
        builds = asyncio.run(s.get_publishable_builds({"Aetherian Archive": reports}))

        (build,) = builds
        assert build.best_player is ronno
        assert build.report_code == WRONG and build.fight_id == 5  # build context unchanged
        assert [c["report_code"] for c in client.calls] == [RONNO_OWN]
        assert client.calls[0]["fight_ids"] == [6]
        assert ronno.mundus == "The Thief"
        assert ronno.class_masteries == NB_MASTERIES
        assert build.build_slug == slug and build.subclasses == ["Ass", "Siphon", "Shadow"]


# --------------------------------------------------------------------------
# Sharing results between builds: same character in the same report only
# --------------------------------------------------------------------------

class TestSharingAndBackfill:

    def _tables(self):
        return {(HKBF, (17,), 7): _fixture("buffs_pure_nightblade.json")}

    def test_same_character_same_report_is_queried_once(self):
        a = _player("Furry wam", HKBF, 17, 7, 100.0)
        b = _player("Furry wam", HKBF, 18, 7, 120.0)  # another boss, same raid
        s, client = _scanner_with(self._tables())
        asyncio.run(s.fetch_mundus_for_builds([_build(a), _build(b, boss="Other Boss")]))
        assert len(client.calls) == 1
        for p in (a, b):
            assert p.mundus == "The Thief"
            assert p.class_masteries == NB_MASTERIES
        # the copy is a separate list
        assert a.class_masteries is not b.class_masteries

    def test_same_name_in_another_report_is_queried_separately(self):
        a = _player("Furry wam", HKBF, 17, 7, 100.0)
        elsewhere = _player("Furry wam", "OTHERREPORT00000", 3, 7, 100.0)
        s, client = _scanner_with(self._tables())
        asyncio.run(s.fetch_mundus_for_builds([_build(a), _build(elsewhere, boss="Other Boss")]))
        assert [c["report_code"] for c in client.calls] == [HKBF, "OTHERREPORT00000"]
        assert elsewhere.mundus == ""
        assert elsewhere.class_masteries is None

    def test_backfill_from_a_later_fight_of_the_same_raid(self):
        first = _player("Furry wam", HKBF, 18, 7, 100.0)   # this fight's table is empty
        later = _player("Furry wam", HKBF, 17, 7, 120.0)
        s, client = _scanner_with(self._tables())
        asyncio.run(s.fetch_mundus_for_builds([_build(first), _build(later, boss="Other Boss")]))
        assert len(client.calls) == 2
        assert first.mundus == "The Thief"
        assert first.class_masteries == NB_MASTERIES

    def test_checked_and_empty_masteries_are_backfilled_with_the_mundus(self):
        # Own query: table with auras but no mundus and no mastery -> [] ;
        # the other fight's result (with mundus) fills both, as for mundus.
        no_mundus = {"totalTime": 1000, "auras": [{"guid": 45565, "totalUptime": 1000}]}
        first = _player("Furry wam", HKBF, 18, 7, 100.0)
        later = _player("Furry wam", HKBF, 17, 7, 120.0)
        tables = dict(self._tables())
        tables[(HKBF, (18,), 7)] = no_mundus
        s, _ = _scanner_with(tables)
        asyncio.run(s.fetch_mundus_for_builds([_build(first), _build(later, boss="Other Boss")]))
        assert first.mundus == "The Thief"
        assert first.class_masteries == NB_MASTERIES

    def test_query_success_without_masteries_records_empty_list(self):
        arc = _player("Thrasos thoughts", HKBF, 17, 12, 100.0, cls="Arcanist",
                      subclasses=["Herald", "Soldier", "Curative"])
        s, _ = _scanner_with({(HKBF, (17,), 12): _fixture("buffs_arcanist_procs_only.json")})
        asyncio.run(s.fetch_mundus_for_builds([_build(arc)]))
        assert arc.mundus == "The Thief"
        assert arc.class_masteries == []

    def test_query_failure_leaves_masteries_unchecked(self):
        p = _player("Furry wam", HKBF, 17, 7, 100.0)
        s, _ = _scanner_with({(HKBF, (17,), 7): RuntimeError("boom")})
        asyncio.run(s.fetch_mundus_for_builds([_build(p)]))
        assert p.mundus == ""
        assert p.class_masteries is None

    def test_already_checked_player_is_not_queried(self):
        p = _player("Furry wam", HKBF, 17, 7, 100.0, mundus="The Lover")
        p.class_masteries = []
        s, client = _scanner_with(self._tables())
        asyncio.run(s.fetch_mundus_for_builds([_build(p)]))
        assert client.calls == []
        assert p.mundus == "The Lover" and p.class_masteries == []

    def test_known_mundus_is_never_overwritten(self):
        p = _player("Furry wam", HKBF, 17, 7, 100.0, mundus="The Lover")
        s, client = _scanner_with(self._tables())
        asyncio.run(s.fetch_mundus_for_builds([_build(p)]))
        assert len(client.calls) == 1          # masteries were unchecked
        assert p.mundus == "The Lover"
        assert p.class_masteries == NB_MASTERIES

    def test_slug_subclasses_and_padding_are_untouched(self):
        p = _player("Furry wam", HKBF, 17, 7, 100.0, subclasses_padded=["Shadow"])
        build = _build(p)
        before = (build.build_slug, list(build.subclasses), list(build.subclasses_padded),
                  list(p.subclasses), list(p.subclasses_padded), p.get_build_slug())
        s, _ = _scanner_with(self._tables())
        asyncio.run(s.fetch_mundus_for_builds([build]))
        assert p.class_masteries == NB_MASTERIES
        assert before == (build.build_slug, list(build.subclasses), list(build.subclasses_padded),
                          list(p.subclasses), list(p.subclasses_padded), p.get_build_slug())


class TestConsolidationCopy:
    """get_publishable_builds copies mundus/masteries between instances of one character."""

    SLUG = "ass-shadow-siphon-a-b"

    def _reports(self, players):
        reports = []
        for p in players:
            r = TrialReport(trial_name="Sanctum Ophidia", boss_name="Trash Builds",
                            fight_id=p.fight_id, report_code=p.report_code, all_players=[p])
            r.common_builds = [CommonBuild(
                build_slug=self.SLUG, subclasses=list(p.subclasses), sets=["A", "B"], count=1,
                report_count=1, best_player=p, all_players=[p], trial_name="Sanctum Ophidia",
                boss_name="Trash Builds", fight_id=p.fight_id, report_code=p.report_code)]
            reports.append(r)
        return {"Sanctum Ophidia": reports}

    def test_copies_from_the_same_character_in_the_same_report(self):
        # Two trash fights of one raid: the lower-DPS one already has results
        seen = _player("Furry wam", HKBF, 10, 7, 100.0, mundus="The Thief")
        seen.class_masteries = list(NB_MASTERIES)
        best = _player("Furry wam", HKBF, 11, 7, 200.0)
        s, client = _scanner_with()
        (build,) = asyncio.run(s.get_publishable_builds(self._reports([seen, best])))
        assert build.best_player is best
        assert best.mundus == "The Thief"
        assert best.class_masteries == NB_MASTERIES
        assert client.calls == []  # nothing left to query

    def test_does_not_copy_from_the_same_name_in_another_report(self):
        other_night = _player("Furry wam", "OTHERREPORT00000", 4, 7, 100.0, mundus="The Lover")
        other_night.class_masteries = ["Share the Spoils"]
        best = _player("Furry wam", HKBF, 17, 7, 200.0)
        s, client = _scanner_with({(HKBF, (17,), 7): _fixture("buffs_pure_nightblade.json")})
        (build,) = asyncio.run(s.get_publishable_builds(self._reports([other_night, best])))
        assert build.best_player is best
        assert [c["report_code"] for c in client.calls] == [HKBF]
        assert best.mundus == "The Thief"
        assert best.class_masteries == NB_MASTERIES


# --------------------------------------------------------------------------
# Fight window carried onto each player at parse time
# --------------------------------------------------------------------------

class _TableClient:
    async def get_report_table(self, **kwargs):
        return {"data": {}}


def test_process_single_fight_stores_the_window_on_each_player(monkeypatch):
    s = TrialScanner(api_client=_TableClient())
    players = [PlayerBuild(character_name="A", player_id=1, class_name="Nightblade", role="dps",
                           report_code="abc", fight_id=12,
                           gear=[GearPiece(slot="head")], abilities_bar1=[Ability(ability_id=1)])]
    monkeypatch.setattr(s.data_parser, "parse_report_data", lambda *a, **k: players)
    monkeypatch.setattr(s.build_analyzer, "analyze_trial_report", lambda tr: tr)
    report = {"code": "abc", "fights": [{"id": 12, "name": "The Mage", "startTime": 90000, "endTime": 250000}]}
    result = asyncio.run(s._process_single_fight(report, "abc", 12, "Aetherian Archive", "The Mage"))
    assert result is not None
    assert (players[0].fight_start_time, players[0].fight_end_time) == (90000, 250000)


# --------------------------------------------------------------------------
# Persistence
# --------------------------------------------------------------------------

class TestPersistence:

    def _round_trip(self, player, tmp_path):
        store = DataStore(str(tmp_path / "builds.json"))
        data = json.loads(json.dumps(store._serialize_build(_build(player))))
        return data, store._deserialize_build(data).best_player

    def test_masteries_and_window_round_trip(self, tmp_path):
        p = _ronno()
        p.class_masteries = list(NB_MASTERIES)
        data, back = self._round_trip(p, tmp_path)
        assert data["best_player"]["class_masteries"] == NB_MASTERIES
        assert back.class_masteries == NB_MASTERIES
        assert (back.fight_start_time, back.fight_end_time) == RONNO_WINDOW

    def test_empty_list_and_none_stay_distinct(self, tmp_path):
        p = _ronno()
        p.class_masteries = []
        assert self._round_trip(p, tmp_path)[1].class_masteries == []
        p.class_masteries = None
        data, back = self._round_trip(p, tmp_path)
        assert data["best_player"]["class_masteries"] is None
        assert back.class_masteries is None

    def test_old_player_without_new_keys_loads_as_unchecked(self, tmp_path):
        store = DataStore(str(tmp_path / "builds.json"))
        old = {"player_name": "@x", "character_name": "X", "class_name": "DragonKnight",
               "mundus": "The Thief", "report_code": HKBF, "fight_id": 17}
        p = store._deserialize_player(old)
        assert p.class_masteries is None
        assert p.fight_start_time is None and p.fight_end_time is None


# --------------------------------------------------------------------------
# Hardening: a bad table or bundle entry costs one build, never the scan
# --------------------------------------------------------------------------

class TestBuffsParseHardening:

    def test_malformed_mastery_window_warns_and_leaves_masteries_unchecked(self, scanner, caplog):
        # A non-numeric totalTime makes class_masteries_from_buffs raise
        # TypeError; the mundus from the same table is still kept.
        table = {"totalTime": "1000", "auras": [
            {"guid": 13975, "totalUptime": 1000},
            {"guid": 263605, "name": "Above and Beyond", "totalUptime": 1000},
        ]}
        p = _player("Furry wam", HKBF, 17, 7, 100.0)
        s, client = _scanner_with({(HKBF, (17,), 7): table})
        with caplog.at_level(logging.WARNING):
            asyncio.run(s.fetch_mundus_for_builds([_build(p)]))
        assert len(client.calls) == 1
        assert p.mundus == "The Thief"
        assert p.class_masteries is None
        assert "Malformed Buffs table for Furry wam; Class Masteries not read" in caplog.text

    def test_malformed_auras_cost_only_that_build(self, scanner, caplog):
        # An unhashable guid makes the mundus lookup raise; the next build is
        # still queried and filled.
        bad = {"totalTime": 1000, "auras": [{"guid": [13975], "totalUptime": 1000}]}
        broken = _player("Broken", HKBF, 18, 3, 100.0)
        fine = _player("Furry wam", HKBF, 17, 7, 100.0)
        s, client = _scanner_with({
            (HKBF, (18,), 3): bad,
            (HKBF, (17,), 7): _fixture("buffs_pure_nightblade.json"),
        })
        with caplog.at_level(logging.WARNING):
            asyncio.run(s.fetch_mundus_for_builds([_build(broken), _build(fine, boss="Other Boss")]))
        assert len(client.calls) == 2
        assert broken.mundus == "" and broken.class_masteries is None
        assert "Malformed Buffs table for Broken; mundus not read" in caplog.text
        assert fine.mundus == "The Thief"
        assert fine.class_masteries == NB_MASTERIES

    @pytest.mark.parametrize("source", [0, None])
    def test_unfiltered_query_reads_mundus_but_not_masteries(self, scanner, source):
        # Without a source id the API returns every friendly player's buffs;
        # a same-class ally's passives must not be credited to this player.
        p = _player("Furry wam", HKBF, 17, source, 100.0)
        s, client = _scanner_with({(HKBF, (17,), source): _fixture("buffs_pure_nightblade.json")})
        asyncio.run(s.fetch_mundus_for_builds([_build(p)]))
        (call,) = client.calls
        assert call["source_id"] == source
        assert p.mundus == "The Thief"
        assert p.class_masteries is None

    def test_only_passive_entries_on_mastery_lines_count(self):
        s = TrialScanner(api_client=object())
        s.game_data = SimpleNamespace(abilities={
            "263873": {"name": "Sorcerer Passive", "skill_line": "Class Mastery (Sorcerer)",
                       "class": "Sorcerer", "type": "passive"},
            # A mastery's group effect: allies carry it at full uptime.
            "268274": {"name": "Calculated Defense", "skill_line": "Class Mastery (Sorcerer)",
                       "class": "Sorcerer", "type": "active"},
            "268275": {"name": "No Type", "skill_line": "Class Mastery (Sorcerer)", "class": "Sorcerer"},
            # Malformed entries are skipped or repaired, never raise.
            "1": {"name": "Bad Line", "skill_line": 5, "type": "passive"},
            "2": {"name": "Class From Line", "skill_line": "Class Mastery (Sorcerer)", "class": 7, "type": "passive"},
            "3": "not a dict",
            "abc": {"name": "Bad Id", "skill_line": "Class Mastery (Sorcerer)", "class": "Sorcerer", "type": "passive"},
        })
        s._mastery_passives_by_class = None
        assert s._mastery_passives("Sorcerer") == {263873: "Sorcerer Passive", 2: "Class From Line"}
        # Ronno (a Nightblade) carries 268274 at 100% from a Sorcerer ally.
        table = _fixture("buffs_own_report_ronno.json")
        assert any(a["guid"] == 268274 and a["totalUptime"] >= table["totalTime"] for a in table["auras"])
        assert class_masteries_from_buffs(table, s._mastery_passives("Sorcerer")) == []
