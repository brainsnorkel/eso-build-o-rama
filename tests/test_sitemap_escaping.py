"""sitemap.xml <loc> values are XML-escaped (beads issue eso-build-o-rama-k0j).

Today's trial and boss names only contain apostrophes, which stay unescaped so
the sitemaps are unchanged. A name with & or < must still give a sitemap that
parses, and that the pre-deploy guard resolves to the page's file.

Run from the project root: PageGenerator loads data files relative to it.
"""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from src.eso_build_o_rama.models import CommonBuild, PlayerBuild  # noqa: E402
from src.eso_build_o_rama.page_generator import PageGenerator  # noqa: E402
from predeploy_guard import LOC, update_file  # noqa: E402

LOC_TAG = "{http://www.sitemaps.org/schemas/sitemap/0.9}loc"


def _build(trial: str, boss: str) -> CommonBuild:
    player = PlayerBuild(character_name="Char", role="dps", trial_name=trial, boss_name=boss, dps=100000.0)
    return CommonBuild(build_slug="ass-herald-ardent-set-a-set-b", subclasses=["Ass", "Herald", "Ardent"],
                       sets=["Set A", "Set B"], count=6, report_count=5, best_player=player,
                       all_players=[player], trial_name=trial, boss_name=boss)


def _sitemap(tmp_path: Path, build: CommonBuild):
    """The generator, its sitemap text and the pages the sitemap should list, in order."""
    pg = PageGenerator(template_dir=str(ROOT / "templates"), output_dir=str(tmp_path / "u51"),
                       update_prefix="u51", write_cards=False)
    text = Path(pg.generate_sitemap([build], pg._group_builds_by_trial([build]))).read_text(encoding="utf-8")
    pages = [pg.HOME_FILE, pg.ABOUT_FILE, pg.TOP_BUILDS_FILE,
             pg.trial_page_filename(build.trial_name), pg.build_page_filename(build)]
    return pg, text, pages


def test_names_with_ampersand_and_angle_bracket_are_escaped(tmp_path):
    pg, text, pages = _sitemap(tmp_path, _build("Tom & Jerry <Keep>", "Boss & Co"))
    assert "&amp;" in text and "&lt;" in text and "&gt;" in text
    # ElementTree raises on a bare & or <, and decodes the entities back
    locs = [loc.text for loc in ET.fromstring(text).iter(LOC_TAG)]
    assert locs == [pg._page_url(name) for name in pages]
    # predeploy_guard reads <loc> with a regex; it must still find each page's file
    update = tmp_path / "u51"
    assert [update_file(update, "u51", url) for url in LOC.findall(text)] == [update / name for name in pages]


def test_apostrophes_stay_unescaped(tmp_path):
    pg, text, pages = _sitemap(tmp_path, _build("Kyne's Aegis", "Lord Falgravn"))
    assert "<loc>https://esobuild.com/u51/kyne's-aegis.html</loc>" in text
    assert "&" not in text
    assert [loc.text for loc in ET.fromstring(text).iter(LOC_TAG)] == [pg._page_url(name) for name in pages]
