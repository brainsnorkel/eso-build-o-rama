"""Build page titles: every build page has a title of its own (bead eso-build-o-rama-opt).

A title names the skill lines (short names), the role, the trial and boss
("Top Builds" on Top Builds pages) and then the signature sets, so the first
60-70 characters, often all a search result or link preview shows, carry the
skill lines, the role and usually the trial. A page's filename is normally
built from the same skill lines and sets within one trial and boss
(PageGenerator.build_page_filename), so different page files get different
titles; a file written for two builds (bead 58f) keeps the last one's.
<title>, og:title and twitter:title all carry the title.
"""
import shutil
import sys
from collections import Counter
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.eso_build_o_rama.build_analyzer import BuildAnalyzer  # noqa: E402
from src.eso_build_o_rama.data_store import DataStore  # noqa: E402
from src.eso_build_o_rama.models import CommonBuild, PlayerBuild  # noqa: E402
from src.eso_build_o_rama.page_generator import PageGenerator  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "u51_sample_builds.json"
DATASETS = {"fixture": FIXTURE, **{u: ROOT / "output" / u / "builds.json" for u in ("u48", "u49", "u50")}}


class _OfflinePageGenerator(PageGenerator):
    """PageGenerator that links the repo's static/ instead of copying it (75 MB per render)."""

    def _copy_static_assets(self):
        target = self.output_dir / "static"
        if not target.exists():
            target.symlink_to(ROOT / "static", target_is_directory=True)


def _generator(out: Path) -> PageGenerator:
    pg = _OfflinePageGenerator(template_dir=str(ROOT / "templates"), output_dir=str(out),
                               update_prefix="u51", update_label="Update 51", write_cards=False)
    pg.is_develop = False  # tmp paths could contain "dev"
    return pg


def _load(path: Path, tmp_path: Path):
    copy = tmp_path / "builds.json"
    shutil.copy2(path, copy)  # never read an archive in place
    return DataStore(builds_file=str(copy)).get_all_builds()


def _build(sets=("Spell Power Cure", "Jorvuld's Guidance"), role="healer", best=True) -> CommonBuild:
    # Curative Runeforms, Herald of the Tome and Soldier of Apocrypha have short
    # names that differ from the full ones, so the expected titles pin which is used.
    player = PlayerBuild(player_name="@one", character_name="One", class_name="Arcanist",
                         role=role, dps=50000.0, report_code="R1")
    return CommonBuild(build_slug="curative-herald-soldier-x", subclasses=["Soldier", "Curative", "Herald"],
                       sets=list(sets) if isinstance(sets, tuple) else sets, count=2, report_count=1,
                       best_player=player if best else None,
                       all_players=[player], trial_name="Lucent Citadel", boss_name="Xoryn")


@pytest.fixture
def pg(tmp_path):
    return _generator(tmp_path / "u51")


def test_title_names_short_skill_lines_role_place_then_sets(pg):
    assert pg._get_page_title(_build()) == (
        "Curative / Herald / Soldier Healer - Lucent Citadel › Xoryn: Jorvuld's Guidance + Spell Power Cure")


def test_top_builds_title_says_top_builds_instead_of_the_place(pg):
    assert pg._get_page_title(_build(), aggregated=True) == (
        "Curative / Herald / Soldier Healer - Top Builds: Jorvuld's Guidance + Spell Power Cure")


@pytest.mark.parametrize("role, word", [("dps", "DPS"), ("tank", "Tank"), ("healer", "Healer")])
def test_title_uses_the_roles_word(pg, role, word):
    assert pg._get_page_title(_build(role=role)).startswith(f"Curative / Herald / Soldier {word} - ")


def test_title_without_sets_or_model_player(pg):
    assert pg._get_page_title(_build(sets=())) == "Curative / Herald / Soldier Healer - Lucent Citadel › Xoryn"
    assert pg._get_page_title(_build(best=False)) == (
        "Curative / Herald / Soldier - Lucent Citadel › Xoryn: Jorvuld's Guidance + Spell Power Cure")


def test_title_skips_blank_padded_and_repeated_set_names(pg):
    odd = (" Spell Power Cure ", "", "  ", "Spell\n Power  Cure", "Spell Power Cure", None)
    assert pg._get_page_title(_build(sets=odd)) == (
        "Curative / Herald / Soldier Healer - Lucent Citadel › Xoryn: Spell Power Cure")


def test_title_ignores_sets_stored_as_a_string_and_trims_the_role(pg):
    assert pg._get_page_title(_build(sets="Spell Power Cure")) == (
        "Curative / Herald / Soldier Healer - Lucent Citadel › Xoryn")
    assert pg._get_page_title(_build(role=" dps ")).startswith("Curative / Herald / Soldier DPS - ")


@pytest.mark.parametrize("name", sorted(DATASETS))
def test_no_two_build_pages_share_a_title(name, tmp_path):
    """Per-boss and Top Builds pages, one title per file on disk (last written wins, as in a render)."""
    path = DATASETS[name]
    if not path.is_file():
        pytest.skip(f"{path} not present")
    builds = _load(path, tmp_path)
    pg = _generator(tmp_path / "u51")
    titles = {PageGenerator.build_page_filename(b): pg._get_page_title(b) for b in builds}
    for role_builds in BuildAnalyzer().aggregate_builds_across_trials(builds).values():
        for b in role_builds:
            titles[f"tldr-{b.build_slug}.html"] = pg._get_page_title(b, aggregated=True)
    assert len(titles) >= (10 if name == "fixture" else 400), len(titles)
    counts = Counter(titles.values())
    shared = sorted(f"{n} pages: {title}" for title, n in counts.items() if n > 1)
    assert not shared, shared[:10]


def test_rendered_pages_carry_the_title_in_title_og_and_twitter(tmp_path):
    builds = _load(FIXTURE, tmp_path)
    pg = _generator(tmp_path / "u51")
    expected = {}
    for b in builds:
        expected[Path(pg.generate_build_page(b, "unknown")).name] = pg._get_page_title(b)
    for role_builds in BuildAnalyzer().aggregate_builds_across_trials(builds).values():
        for b in role_builds:
            expected[Path(pg.generate_aggregated_build_page(b, "unknown")).name] = (
                pg._get_page_title(b, aggregated=True))
    assert len(expected) == 10  # 8 per-boss pages and 2 Top Builds pages
    for name, title in sorted(expected.items()):
        soup = BeautifulSoup((pg.output_dir / name).read_text(encoding="utf-8"), "html.parser")
        assert soup.title.get_text() == f"{title} | ESO Build Guide", name
        assert soup.find("meta", property="og:title")["content"] == f"{title} | ESO Build", name
        assert soup.find("meta", attrs={"name": "twitter:title"})["content"] == title, name
    assert len(set(expected.values())) == len(expected)
