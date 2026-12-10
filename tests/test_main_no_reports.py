"""main.py when the scan returns no reports (an ESO Logs outage returns []).

The run rebuilds the pages from the saved builds.json, as the no-publishable-
builds path does, so it stays green and redeploys the last good data. With no
saved builds (missing or empty builds.json) no update pages are written and the
pre-deploy guard still refuses the tree. The scanner is a stub: no network.
"""
import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from predeploy_guard import main as predeploy_guard  # noqa: E402
from src.eso_build_o_rama.data_store import DataStore  # noqa: E402
from src.eso_build_o_rama.main import ESOBuildORM  # noqa: E402
from src.eso_build_o_rama.page_generator import PageGenerator  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "u51_sample_builds.json"
CONFIG_PATH = ROOT / "data" / "update_config.json"
CONFIG = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
# The router page is written from the real config, so render the update it points at.
ACTIVE = CONFIG["active_update"]
PREFIX = CONFIG["updates"].get(ACTIVE, {}).get("path_prefix") or ACTIVE


class _OfflinePageGenerator(PageGenerator):
    def _copy_static_assets(self):
        target = self.output_dir / "static"
        if not target.exists():
            target.symlink_to(ROOT / "static", target_is_directory=True)


class _NoReportsScanner:
    """ESO Logs answering with no ranked reports."""

    def __init__(self):
        self.calls = []
        scanner = self

        class _Client:
            async def get_rate_limit_data(self):
                scanner.calls.append("rate_limit")
                return None

        self.api_client = _Client()

    async def scan_all_trials(self, trials, top_n=12):
        self.calls.append(("scan", [t["id"] for t in trials]))
        return {}

    async def get_publishable_builds(self, all_reports):
        raise AssertionError("no reports: there is nothing to analyse")

    async def close(self):
        self.calls.append("close")


@pytest.fixture
def out_root(tmp_path):
    base = tmp_path
    while "dev" in str(base).lower():   # "dev" in the path switches the generator to dev mode
        base = Path(tempfile.mkdtemp(prefix="no-reports-", dir="/tmp"))
    return base / "output"


def _app(out_root: Path, builds) -> ESOBuildORM:
    update = out_root / PREFIX
    update.mkdir(parents=True)
    if isinstance(builds, Path):
        shutil.copy2(builds, update / "builds.json")
    elif builds is not None:
        (update / "builds.json").write_text(builds, encoding="utf-8")
    app = ESOBuildORM.__new__(ESOBuildORM)   # no real API client
    app.update_version = ACTIVE
    app.scanner = _NoReportsScanner()
    app.page_generator = _OfflinePageGenerator(
        template_dir=str(ROOT / "templates"), output_dir=str(update),
        update_prefix=PREFIX, update_label="Update", write_cards=False,
    )
    app.data_store = DataStore(builds_file=str(update / "builds.json"))
    app.trials_file = ROOT / "data" / "trials.json"
    return app


def _guard(out_root: Path) -> int:
    return predeploy_guard([str(out_root), "--config", str(CONFIG_PATH), "--current-prefix", PREFIX])


def test_no_reports_regenerates_the_saved_builds_and_the_guard_passes(out_root, caplog, capsys):
    app = _app(out_root, FIXTURE)
    saved = (out_root / PREFIX / "builds.json").read_bytes()
    asyncio.run(app.run(trial_id=1))

    assert ("scan", [1]) in app.scanner.calls and app.scanner.calls[-1] == "close"
    assert "No reports found! Regenerating pages from saved builds" in caplog.text
    update = out_root / PREFIX
    for name in ("index.html", "sitemap.xml", "build-finder.html"):
        assert (update / name).is_file(), name
    assert len(list(update.glob("*.html"))) > 10
    for name in ("index.html", "updates.html", "sitemap-index.xml", "robots.txt"):
        assert (out_root / name).is_file(), name
    assert (update / "builds.json").read_bytes() == saved   # the last good data, untouched
    assert _guard(out_root) == 0, capsys.readouterr().out


@pytest.mark.parametrize("builds, problem", [
    (None, "builds.json is missing or unreadable"),
    ('{"trials": {}, "last_full_update": null}', "builds.json has no trials"),
])
def test_no_reports_and_no_saved_builds_cannot_deploy(out_root, capsys, builds, problem):
    app = _app(out_root, builds)
    asyncio.run(app.run(trial_id=1))

    assert not (out_root / PREFIX / "index.html").exists()
    assert _guard(out_root) == 1
    printed = capsys.readouterr().out
    assert f"{PREFIX}/index.html is missing" in printed
    assert problem in printed
