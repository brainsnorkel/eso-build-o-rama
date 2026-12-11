"""scripts/deployment_check.py: the per-update output layout and check 3's model player.

Pages live in <output root>/<prefix>/; <output root>/index.html is only the
router. The checker is given either the output root (it then checks
<root>/<prefix>/ in full and the root pages lightly) or an update directory.
A real render of tests/fixtures/u51_sample_builds.json through main.py's
regenerate path (which also writes the root pages) is the good tree; no ESO
Logs access.
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import deployment_check  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402
from deployment_check import NON_BUILD_PAGES, DeploymentChecker, LayoutError, resolve_layout  # noqa: E402
from src.eso_build_o_rama.data_store import DataStore  # noqa: E402
from src.eso_build_o_rama.page_generator import PageGenerator  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "u51_sample_builds.json"
CONFIG = json.loads((ROOT / "data" / "update_config.json").read_text(encoding="utf-8"))
# The prefix the checker picks by default, so the good tree passes with no --update.
CURRENT = CONFIG["updates"].get(CONFIG["current_update"], {}).get("path_prefix") or CONFIG["current_update"]
MODEL_PLAYER_VALUE = re.compile(r'(<div class="label">Model player</div>\s*<div class="value">).*?(</div>)', re.S)


class _OfflinePageGenerator(PageGenerator):
    """Links the repo's static/ instead of copying it."""

    def _copy_static_assets(self):
        target = self.output_dir / "static"
        if not target.exists():
            target.symlink_to(ROOT / "static", target_is_directory=True)


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    """<root>/index.html, updates.html, ... and <root>/<CURRENT>/ from the fixture."""
    from src.eso_build_o_rama.main import ESOBuildORM

    base = tmp_path_factory.mktemp("deploy-check")
    while "dev" in str(base).lower():   # "dev" in the path switches the generator to dev mode
        base = Path(tempfile.mkdtemp(prefix="deploy-check-", dir="/tmp"))
    root = base / "output"
    update = root / CURRENT
    update.mkdir(parents=True)
    shutil.copy2(FIXTURE, update / "builds.json")
    app = ESOBuildORM.__new__(ESOBuildORM)   # no API client: only the page path runs
    app.update_version = CONFIG["current_update"]
    app.page_generator = _OfflinePageGenerator(
        template_dir=str(ROOT / "templates"), output_dir=str(update),
        update_prefix=CURRENT, update_label="Update 51", write_cards=False,
    )
    app.data_store = DataStore(builds_file=str(update / "builds.json"))
    asyncio.run(app._regenerate_from_saved_builds())
    assert (root / "index.html").is_file() and (update / "index.html").is_file()
    return root


@pytest.fixture
def copy(site, tmp_path):
    out = tmp_path / "output"
    shutil.copytree(site, out, symlinks=True)
    return out


def _run_main(argv, capsys):
    with pytest.raises(SystemExit) as exit_info:
        deployment_check.main(argv)
    return exit_info.value.code, capsys.readouterr().out


def _first_build_page(update: Path) -> Path:
    """The first build page check 3 samples (it samples by file name)."""
    stems = DeploymentChecker(str(update))._trial_page_stems()
    pages = sorted(p for p in update.glob("*.html") if p.name not in NON_BUILD_PAGES and p.stem not in stems)
    return pages[0]


# --- layout ---------------------------------------------------------------------


def test_an_output_root_is_checked_through_its_current_update(site, capsys):
    code, out = _run_main([str(site)], capsys)
    assert code == 0, out
    assert f"Update Directory: {site / CURRENT}" in out
    assert "CHECK R: Root Pages" in out
    assert f"updates.html links {CURRENT}/index.html" in out
    assert "All checks passed" in out


def test_an_update_directory_is_checked_as_before(site, capsys):
    code, out = _run_main([str(site / CURRENT)], capsys)
    assert code == 0, out
    assert f"Output Directory: {site / CURRENT}" in out
    assert "CHECK R" not in out


def test_an_explicit_update_is_used_under_an_output_root(copy, capsys):
    (copy / CURRENT).rename(copy / "u49")
    code, out = _run_main([str(copy), "--update", "u49"], capsys)
    assert code == 0, out
    assert f"Update Directory: {copy / 'u49'}" in out
    assert "updates.html links u49/index.html" in out
    assert "Root router target(s) not in" in out   # the router still points at the moved update: a warning


def test_resolve_layout(copy):
    assert resolve_layout(copy) == (copy / CURRENT, copy, CURRENT)
    assert resolve_layout(copy, CURRENT) == (copy / CURRENT, copy, CURRENT)
    assert resolve_layout(copy / CURRENT) == (copy / CURRENT, None, CURRENT)
    assert resolve_layout(copy / CURRENT, CURRENT) == (copy / CURRENT, None, CURRENT)
    with pytest.raises(LayoutError, match="is not the u49 directory"):
        resolve_layout(copy / CURRENT, "u49")


def test_an_output_root_without_the_update_is_an_error_not_a_page_check(copy, capsys):
    """The root index.html is the router: checking it as a home page gave five
    misleading failures ('Home page has no trials', ...)."""
    (copy / CURRENT).rename(copy / "u49")
    code, out = _run_main([str(copy)], capsys)
    assert code == 1
    assert "is an output root (index.html redirects to" in out and f"has no {CURRENT}/index.html" in out
    assert "update directories here: ['u49']" in out
    assert "CHECK 0" not in out


def test_the_update_layout_reads_the_prefix_from_the_config(copy, tmp_path):
    config = tmp_path / "update_config.json"
    config.write_text(json.dumps({"current_update": "u52", "updates": {"u52": {"path_prefix": "x52"}}}),
                      encoding="utf-8")
    (copy / CURRENT).rename(copy / "x52")
    assert resolve_layout(copy, config_path=config) == (copy / "x52", copy, "x52")


# --- root pages -------------------------------------------------------------------


def test_root_check_passes_on_the_real_root_pages(site):
    checker = DeploymentChecker(str(site / CURRENT), root_dir=str(site))
    assert checker.check_root_pages(), checker.errors


@pytest.mark.parametrize("change, problem", [
    (lambda root: (root / "index.html").unlink(), "Root router page not found"),
    (lambda root: (root / "index.html").write_text("<html>hi</html>", encoding="utf-8"), "has no redirect"),
    (lambda root: (root / "updates.html").unlink(), "Updates page not found"),
])
def test_root_check_fails_without_a_router_or_updates_page(copy, change, problem):
    change(copy)
    checker = DeploymentChecker(str(copy / CURRENT), root_dir=str(copy))
    assert not checker.check_root_pages()
    assert any(problem in e for e in checker.errors), checker.errors


def test_a_router_to_another_update_only_warns(copy):
    """A local tree may hold only the update just generated; predeploy_guard is the strict check."""
    text = (copy / "index.html").read_text(encoding="utf-8")
    (copy / "index.html").write_text(text.replace(f"{CONFIG['active_update']}/index.html", "u40/index.html"),
                                     encoding="utf-8")
    checker = DeploymentChecker(str(copy / CURRENT), root_dir=str(copy))
    assert checker.check_root_pages(), checker.errors
    assert any("not the active update's" in w for w in checker.warnings), checker.warnings
    assert any("u40/index.html" in w and "not in" in w for w in checker.warnings), checker.warnings


# --- check 3: model player --------------------------------------------------------


def test_check_3_reads_the_model_player_box(site, capsys):
    checker = DeploymentChecker(str(site / CURRENT))
    assert checker.check_3_build_pages(), checker.errors
    page = _first_build_page(site / CURRENT)
    shown = re.sub(r"<[^>]+>", " ", MODEL_PLAYER_VALUE.search(page.read_text(encoding="utf-8")).group(0))
    player = " ".join(shown.split()[2:])   # drop "Model player"
    assert player and player != "Unknown"
    assert f"Player={player[:20]}," in capsys.readouterr().out


@pytest.mark.parametrize("value", ['<span class="player-char">Unknown</span>', "", "  \n  "])
def test_check_3_fails_when_the_model_player_is_unknown_or_empty(copy, value):
    """p.subtitle (the site tagline) is still on the page, so the old selector passed this."""
    page = _first_build_page(copy / CURRENT)
    html, n = MODEL_PLAYER_VALUE.subn(lambda m: m.group(1) + value + m.group(2), page.read_text(encoding="utf-8"))
    assert n == 1
    assert 'class="subtitle"' in html
    page.write_text(html, encoding="utf-8")
    checker = DeploymentChecker(str(copy / CURRENT))
    assert not checker.check_3_build_pages()
    assert any(f"{page.stem[:50]}" in e and "Best player is Unknown" in e for e in checker.errors), checker.errors


def test_check_3_fails_without_a_model_player_box(copy):
    page = _first_build_page(copy / CURRENT)
    html = page.read_text(encoding="utf-8").replace('<div class="label">Model player</div>',
                                                    '<div class="label">Player</div>')
    page.write_text(html, encoding="utf-8")
    checker = DeploymentChecker(str(copy / CURRENT))
    assert not checker.check_3_build_pages()
    assert any("No best player found" in e for e in checker.errors), checker.errors


# --- config that is missing or malformed ------------------------------------------


@pytest.mark.parametrize("config", [None, "{", "[]", '{"current_update": null, "updates": null}',
                                    '{"current_update": "u51", "updates": {"u51": null}}'])
def test_an_update_directory_does_not_need_the_config(copy, tmp_path, config):
    """The config only locates the update under an output root; an update
    directory given directly was checked before the config was read at all."""
    path = tmp_path / "update_config.json"
    if config is not None:
        path.write_text(config, encoding="utf-8")
    assert resolve_layout(copy / CURRENT, config_path=path)[:2] == (copy / CURRENT, None)


@pytest.mark.parametrize("config", [None, "{", '{"current_update": null, "updates": null}'])
def test_an_output_root_with_an_unusable_config_is_a_layout_error(copy, tmp_path, config):
    path = tmp_path / "update_config.json"
    if config is not None:
        path.write_text(config, encoding="utf-8")
    with pytest.raises(LayoutError, match="is an output root"):
        resolve_layout(copy, config_path=path)


def test_root_check_with_a_null_updates_map_does_not_crash(copy, tmp_path):
    path = tmp_path / "update_config.json"
    path.write_text(json.dumps({"active_update": CONFIG["active_update"], "updates": None}), encoding="utf-8")
    checker = DeploymentChecker(str(copy / CURRENT), root_dir=str(copy), config_path=path)
    assert checker.check_root_pages(), checker.errors


# --- check 2: trial pages the home page links ---------------------------------------


def _home_tiles(update: Path):
    """(trial page href, shows builds) for each trial tile on the update's home page."""
    stems = DeploymentChecker(str(update))._trial_page_stems()
    soup = BeautifulSoup((update / "index.html").read_text(encoding="utf-8"), "html.parser")
    return [(a["href"], a.find(class_="tile-empty") is None)
            for a in soup.select("a.tile") if Path(a["href"]).stem in stems]


def test_check_2_passes_with_no_data_tiles_that_have_no_page(site):
    """Tiles for trials without builds link pages that are never generated: not an error."""
    tiles = _home_tiles(site / CURRENT)
    assert any(not data and not (site / CURRENT / href).is_file() for href, data in tiles)
    checker = DeploymentChecker(str(site / CURRENT))
    assert checker.check_2_trial_pages(), checker.errors
    assert checker.errors == []


def test_check_2_fails_when_a_trial_page_the_home_page_shows_builds_for_is_missing(copy):
    """Check 2 only read the trial pages on disk, so a deleted one went unnoticed."""
    href = next(href for href, data in _home_tiles(copy / CURRENT) if data)
    (copy / CURRENT / href).unlink()
    checker = DeploymentChecker(str(copy / CURRENT))
    assert not checker.check_2_trial_pages()
    assert checker.errors == [f"❌ ERROR: Home page shows builds for {Path(href).stem} but its trial page "
                              f"{href} is missing"]


# --- pre-merge-check.sh -------------------------------------------------------------


def _pre_merge(args, cwd):
    env = {k: v for k, v in os.environ.items() if k not in ("ESOLOGS_ID", "ESOLOGS_SECRET")}
    env["PYTHON"] = sys.executable
    return subprocess.run(["bash", str(ROOT / "scripts" / "pre-merge-check.sh"), *args], cwd=cwd, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)


@pytest.mark.parametrize("args", [[], ["--update", CURRENT], ["output-dev"], ["output-dev", "--update", CURRENT]])
def test_pre_merge_check_defaults_to_output_dev_when_the_first_argument_is_an_option(site, tmp_path, args):
    """'--update u51' alone used to become the output directory: the script then
    found no '--update' directory and offered to run a live scan."""
    shutil.copytree(site, tmp_path / "output-dev", symlinks=True)
    result = _pre_merge(args, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Output directory: output-dev\n" in result.stdout
    assert f"Update Directory: {tmp_path / 'output-dev' / CURRENT}" in result.stdout
    assert "ALL CHECKS PASSED" in result.stdout


def test_check_5_requires_all_players_icons(tmp_path):
    """Check 5 (shared with static_prune: builds_json_icon_stems) needs the icon
    of every bar of every player of a build, all_players included, not only the
    best player's. Its own tmp update with a real static/icons, never the
    fixtures above, whose static/ is a link to the repo's."""
    update = tmp_path / "u51"
    (update / "static" / "icons").mkdir(parents=True)
    build = {"build_slug": "x",
             "best_player": {"abilities_bar1": [{"ability_icon": "best_icon", "ability_name": "Best"}]},
             "all_players": [{"abilities_bar2": [{"ability_icon": "other_icon", "ability_name": "Other"}]}]}
    (update / "builds.json").write_text(json.dumps({"trials": {"T": {"builds": [build]}}}), encoding="utf-8")
    (update / "static" / "icons" / "best_icon.png").write_bytes(b"png")
    checker = DeploymentChecker(str(update))
    assert not checker.check_5_builds_json_icons()
    assert any("other_icon (Other)" in e and "1 of 2" in e for e in checker.errors), checker.errors
    (update / "static" / "icons" / "other_icon.png").write_bytes(b"png")
    assert DeploymentChecker(str(update)).check_5_builds_json_icons()
