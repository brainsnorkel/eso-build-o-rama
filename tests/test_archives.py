"""
scripts/regenerate_archive.py and the archived mode of the pages (o56).

- Every refusal: unknown prefix, status not "archived", the current or active
  update, a development-mode output path, a missing, symlinked or unreadable
  builds.json, or one with no readable build. A refusal writes and deletes
  nothing.
- One module-scoped run of the script, in a subprocess with the ESO Logs
  credentials unset and sockets disabled, from a tmp copy of the repo whose
  path contains "development" (as the owner's checkouts do) with the default
  --output-root, on a trimmed u50 builds.json (two trials, so the social cards
  are quick to draw) with --clean and planted files: no root pages, the orphan
  page and its stale card go, data and symlinks stay, production canonicals,
  no development markers, every linked CSV and social card exists, archived
  wording and the freeze date.
- Small in-process runs for the exit status: 1 when a page fails to render,
  when stale pages without --clean have a bad canonical or CSV link, when the
  render writes nothing, or when the generator is not archived after all.
- The u51 fixture rendered through main.py's --regenerate-only path: no
  archived wording, and main.py still writes the root pages and prunes cards.

Nothing under output/ is written: the committed u50 builds.json is read and
copied to tmp, and every render goes to a tmp directory. The committed archive
pages are not checked here.
"""

import asyncio
import html
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import regenerate_archive  # noqa: E402
from src.eso_build_o_rama.data_store import DataStore  # noqa: E402
from src.eso_build_o_rama.page_generator import PageGenerator  # noqa: E402

SCRIPT = ROOT / "scripts" / "regenerate_archive.py"
FIXTURE = ROOT / "tests" / "fixtures" / "u51_sample_builds.json"
ARCHIVE_SOURCE = ROOT / "output" / "u50" / "builds.json"
PREFIX = "u50"
SITE = "https://esobuild.com"
KEEP_TRIALS = ("Kyne's Aegis", "Rockgrove")   # an apostrophe trial; both count for Top Builds
BUILDS_PER_TRIAL = 4
ROOT_PAGES = ("index.html", "updates.html", "sitemap-index.xml", "robots.txt")


# --- helpers -----------------------------------------------------------------


def _work_dir(tmp_path_factory, name: str) -> Path:
    """A tmp directory whose path has no 'dev' in it (that would switch the
    generator to development mode). pytest's base temp dir lives under a random
    system path, so fall back to a fresh /tmp directory if it is unlucky."""
    base = tmp_path_factory.mktemp(name)
    while "dev" in str(base).lower():
        base = Path(tempfile.mkdtemp(prefix=f"{name}-", dir="/tmp"))
    return base


def _trimmed_archive_builds(keep=KEEP_TRIALS, per_trial=BUILDS_PER_TRIAL) -> dict:
    """The committed u50 builds.json cut to the trials in keep, per_trial builds each."""
    data = json.loads(ARCHIVE_SOURCE.read_text(encoding="utf-8"))
    trials = {name: dict(data["trials"][name]) for name in keep}
    for trial in trials.values():
        trial["builds"] = trial["builds"][:per_trial]
    return {"trials": trials, "last_full_update": data.get("last_full_update")}


def _latest_last_updated(builds_json: Path) -> str:
    """Independent of the generator: the latest trial last_updated, UTC, as Z."""
    trials = json.loads(builds_json.read_text(encoding="utf-8"))["trials"]
    latest = max(datetime.fromisoformat(t["last_updated"]) for t in trials.values())
    return latest.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _snapshot(directory: Path) -> dict:
    """Every path under directory (symlinks not followed) with its bytes or target."""
    snap = {}
    for path in sorted(directory.rglob("*")):
        rel = str(path.relative_to(directory))
        if path.is_symlink():
            snap[rel] = ("link", os.readlink(path))
        elif path.is_file():
            snap[rel] = ("file", path.read_bytes())
        else:
            snap[rel] = ("dir", None)
    return snap


def _pages(directory: Path):
    return sorted(p for p in directory.glob("*.html") if p.is_file() and not p.is_symlink())


def _soup(page: Path) -> BeautifulSoup:
    return BeautifulSoup(page.read_text(encoding="utf-8"), "html.parser")


# --- refusals ----------------------------------------------------------------


def _config(current="u51", active="u51", status="archived") -> dict:
    return {
        "current_update": current,
        "active_update": active,
        "updates": {
            "u50": {"label": "Update 50", "path_prefix": "u50", "status": status, "partition": 29},
            "u51": {"label": "Update 51", "path_prefix": "u51", "status": "active", "partition": 30},
        },
    }


REFUSALS = {
    # case: (config or None for the repo's, prefix, output root name, builds.json text or None, message)
    "unknown prefix": (None, "u99", "out", "valid", "is not an update"),
    "status not archived": (_config(status="pending"), "u50", "out", "valid", "not 'archived'"),
    "current update": (_config(current="u50"), "u50", "out", "valid", "is the current_update"),
    "repo's current update": (None, "u51", "out", "valid", "not 'archived'"),
    "dev output path": (None, "u50", "output-dev", "valid", "development"),
    "no builds.json": (None, "u50", "out", None, "missing or unreadable"),
    "corrupt builds.json": (None, "u50", "out", "{not json", "missing or unreadable"),
    "builds.json without trials": (None, "u50", "out", '{"trials": {}}', "missing or unreadable"),
    "builds.json without builds": (
        None, "u50", "out",
        '{"trials": {"Rockgrove": {"builds": [], "last_updated": "2026-10-01T00:00:00"}}}',
        "no trial has any builds"),
    "builds.json with no readable build": (
        None, "u50", "out", '{"trials": {"Rockgrove": {"builds": [{"all_players": 5}]}}}',
        "none of its builds can be read"),
    "symlinked builds.json": (None, "u50", "out", "symlink", "missing or unreadable"),
}


@pytest.mark.parametrize("case", list(REFUSALS))
def test_refusal_writes_and_deletes_nothing(case, tmp_path_factory, monkeypatch, caplog):
    config, prefix, root_name, builds, message = REFUSALS[case]
    work = _work_dir(tmp_path_factory, "refuse")
    if config is not None:
        config_file = work / "update_config.json"
        config_file.write_text(json.dumps(config), encoding="utf-8")
        monkeypatch.setattr(regenerate_archive, "CONFIG", config_file)
    update = work / root_name / prefix
    update.mkdir(parents=True)
    if builds == "valid":
        (update / "builds.json").write_text(json.dumps(_trimmed_archive_builds()), encoding="utf-8")
    elif builds == "symlink":   # a valid builds.json, but another update's
        elsewhere = work / "elsewhere.json"
        elsewhere.write_text(json.dumps(_trimmed_archive_builds()), encoding="utf-8")
        (update / "builds.json").symlink_to(elsewhere)
    elif builds is not None:
        (update / "builds.json").write_text(builds, encoding="utf-8")
    (update / "old-page.html").write_text("<html>orphan</html>", encoding="utf-8")
    (update / "rockgrove-data.csv").write_text("a,b\n", encoding="utf-8")
    before = _snapshot(work)

    with caplog.at_level("ERROR", logger="regenerate_archive"):
        code = regenerate_archive.regenerate(prefix, work / root_name, clean=True)

    assert code == 2
    assert message in caplog.text, caplog.text
    assert _snapshot(work) == before, "a refused run changed files"


def test_archived_active_update_is_allowed(tmp_path_factory, monkeypatch):
    """During an update flip's soft launch the outgoing update is archived but is
    still the active_update (the root redirect); that is when it is regenerated."""
    work = _work_dir(tmp_path_factory, "softlaunch")
    config_file = work / "update_config.json"
    config_file.write_text(json.dumps(_config(active="u50")), encoding="utf-8")
    monkeypatch.setattr(regenerate_archive, "CONFIG", config_file)
    update = work / "out" / "u50"
    update.mkdir(parents=True)
    (update / "builds.json").write_text(json.dumps(_trimmed_archive_builds()), encoding="utf-8")
    regenerate_archive.check_preconditions("u50", work / "out")  # does not raise Refusal


def test_dev_mode_is_judged_below_the_repo_root(tmp_path_factory, monkeypatch):
    """As main.py's output/<prefix> is relative to the repo: a checkout under
    ~/development is not development mode, but output-dev/ in it is, and
    so is "dev" anywhere in an output root outside the repo."""
    work = _work_dir(tmp_path_factory, "rootpath")
    repo = work / "my-development" / "repo"
    repo.mkdir(parents=True)
    monkeypatch.setattr(regenerate_archive, "ROOT", repo.resolve())
    gen = regenerate_archive.generator_path
    assert gen(repo / "output" / "u50") == Path("output/u50")
    assert not PageGenerator.is_dev_output(gen(repo / "output" / "u50"))
    assert gen(repo / "output-dev" / "u50") == Path("output-dev/u50")
    assert PageGenerator.is_dev_output(gen(repo / "output-dev" / "u50"))
    outside = work / "outside-development" / "u50"
    assert gen(outside).is_absolute() and PageGenerator.is_dev_output(gen(outside))


# --- one archived render, through the script's command line --------------------

RUNNER = """
import runpy, socket, sys

def no_network(*args, **kwargs):
    raise RuntimeError("network access attempted")

socket.socket.connect = no_network
socket.socket.connect_ex = no_network
socket.create_connection = no_network
socket.getaddrinfo = no_network
script = sys.argv[1]
sys.argv = sys.argv[1:]
try:
    runpy.run_path(script, run_name="__main__")
    code = 0
except SystemExit as exit_:
    code = exit_.code
print("API_CLIENT_IMPORTED", "src.eso_build_o_rama.api_client" in sys.modules)
sys.exit(code)
"""


STALE_CARD = "unknown-20251001-old-orphan-0123456789.png"   # the name pattern _card_name writes


def _repo_copy(work: Path) -> Path:
    """A stand-in repo root at a path containing "development", like the owner's
    checkouts: the script is copied (it finds the repo from its own resolved
    path), every other top-level entry is a symlink to the real one, except
    output/, which is empty."""
    repo = work / "my-development" / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy2(SCRIPT, repo / "scripts" / SCRIPT.name)
    for entry in ROOT.iterdir():
        if entry.name not in ("output", "output-dev", "scripts", ".git"):
            (repo / entry.name).symlink_to(entry)
    (repo / "output").mkdir()
    return repo


@pytest.fixture(scope="module")
def archive_run(tmp_path_factory):
    work = _work_dir(tmp_path_factory, "archive")
    repo = _repo_copy(work)
    out_root = repo / "output"
    update = out_root / PREFIX
    update.mkdir(parents=True)
    (update / "builds.json").write_text(json.dumps(_trimmed_archive_builds(), indent=2), encoding="utf-8")
    # Planted: an orphan page, an unlinked CSV, a nested page, and a symlinked
    # page whose target lives outside the update directory.
    (update / "unknown-20251001-old-orphan.html").write_text("<html>old</html>", encoding="utf-8")
    (update / "keep-me-data.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    (update / "nested").mkdir()
    (update / "nested" / "page.html").write_text("<html>nested</html>", encoding="utf-8")
    outside = work / "outside"
    outside.mkdir()
    (outside / "target.html").write_text("<html>outside</html>", encoding="utf-8")
    (update / "outside-link.html").symlink_to(outside / "target.html")
    (update / "cards").mkdir()
    (update / "cards" / STALE_CARD).write_bytes(b"old card")
    builds_before = (update / "builds.json").read_bytes()

    env = {k: v for k, v in os.environ.items() if k not in ("ESOLOGS_ID", "ESOLOGS_SECRET")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # No --output-root: the default, <repo>/output, whose absolute path has "dev" in it.
    proc = subprocess.run(
        [sys.executable, "-c", RUNNER, str(repo / "scripts" / SCRIPT.name), PREFIX, "--clean"],
        cwd=work, env=env, capture_output=True, text=True, timeout=600,
    )
    return {
        "proc": proc, "work": work, "out_root": out_root, "update": update,
        "outside": outside, "builds_before": builds_before,
    }


def test_script_runs_without_credentials_or_network(archive_run):
    proc = archive_run["proc"]
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "API_CLIENT_IMPORTED False" in proc.stdout, proc.stdout
    assert "network access attempted" not in proc.stdout + proc.stderr
    assert "wrote " in proc.stderr and "removed 1" in proc.stderr, proc.stderr
    assert "pruned 1 unused social cards" in proc.stderr, proc.stderr


def test_script_writes_no_root_pages(archive_run):
    out_root = archive_run["out_root"]
    assert sorted(p.name for p in out_root.iterdir()) == [PREFIX]
    for name in ROOT_PAGES:
        assert not (out_root / name).exists(), name
        assert not (out_root.parent / name).exists(), name
    assert not (archive_run["work"] / "index.html").exists()


def test_clean_removes_orphan_pages_and_keeps_everything_else(archive_run):
    update, outside = archive_run["update"], archive_run["outside"]
    assert not (update / "unknown-20251001-old-orphan.html").exists()
    assert (update / "builds.json").read_bytes() == archive_run["builds_before"]
    assert (update / "keep-me-data.csv").read_text(encoding="utf-8") == "x,y\n1,2\n"
    assert (update / "nested" / "page.html").read_text(encoding="utf-8") == "<html>nested</html>"
    assert (update / "outside-link.html").is_symlink()
    assert (outside / "target.html").read_text(encoding="utf-8") == "<html>outside</html>"


def test_unused_social_cards_are_pruned(archive_run):
    cards = archive_run["update"] / "cards"
    assert not (cards / STALE_CARD).exists()
    assert any(cards.glob("*.png"))


def test_rendered_pages_are_the_ones_builds_json_produces(archive_run):
    names = {p.name for p in _pages(archive_run["update"])}
    builds = DataStore(builds_file=str(archive_run["update"] / "builds.json")).get_all_builds()
    want = {PageGenerator.build_page_filename(b) for b in builds}
    want |= {PageGenerator.trial_page_filename(t) for t in KEEP_TRIALS}
    want |= {"index.html", "about.html", "build-finder.html", "tldr-top-builds.html"}
    assert want <= names
    assert all(n in want or n.startswith("tldr-") for n in names), sorted(names - want)


def test_canonical_and_og_url_are_production_urls(archive_run):
    pages = _pages(archive_run["update"])
    assert len(pages) > 10
    for page in pages:
        soup = _soup(page)
        want = f"{SITE}/{PREFIX}/{page.name}"
        canonical = [t.get("href") for t in soup.find_all("link", rel="canonical")]
        og_url = [t.get("content") for t in soup.find_all("meta", attrs={"property": "og:url"})]
        assert canonical == [want], page.name
        assert og_url == [want], page.name
    robots = (archive_run["update"] / "robots.txt").read_text(encoding="utf-8")
    assert f"Sitemap: {SITE}/{PREFIX}/sitemap.xml" in robots


def test_no_development_markers(archive_run):
    update = archive_run["update"]
    for path in [*_pages(update), update / "sitemap.xml", update / "robots.txt"]:
        text = path.read_text(encoding="utf-8")
        assert "brainsnorkel.github.io" not in text, path.name
        assert "[DEV]" not in text and 'class="dev-badge"' not in text, path.name


def test_every_linked_csv_exists(archive_run):
    update = archive_run["update"]
    linked = set()
    for page in _pages(update):
        for a in _soup(page).find_all("a", href=True):
            if a["href"].endswith(".csv"):
                linked.add(html.unescape(a["href"]))
    want = {"all-trials-data.csv", "kynes-aegis-data.csv", "rockgrove-data.csv"}
    assert want <= linked, linked
    missing = sorted(name for name in linked if not (update / name).is_file())
    assert not missing, missing


def test_every_page_has_its_social_card_file(archive_run):
    update = archive_run["update"]
    for page in _pages(update):
        images = [t.get("content") for t in _soup(page).find_all("meta", attrs={"property": "og:image"})]
        assert len(images) == 1 and images[0].startswith(f"{SITE}/{PREFIX}/cards/"), (page.name, images)
        assert (update / "cards" / images[0].rsplit("/", 1)[1]).is_file(), (page.name, images)


def test_archived_wording(archive_run):
    update = archive_run["update"]
    for page in _pages(update):
        text = page.read_text(encoding="utf-8")
        assert "Update 50 · archived</span>" in text, page.name
        assert "updated daily" not in text, page.name
        assert "Archived. Last updated <span" in text, page.name
    about = _soup(update / "about.html").get_text(" ", strip=True)
    assert "so far" not in about
    assert "Update 50 is archived" in about
    assert '"what was meta in Update 50?"' in about
    assert "up-to-date" not in about and "right now" not in about
    home = _soup(update / "index.html")
    description = home.find("meta", attrs={"name": "description"})["content"]
    assert "updated daily" not in description
    assert description.endswith(" DPS, tank, and healer builds from Update 50."), description
    empty = [p.get_text(" ", strip=True) for p in home.select("p.tile-empty")]   # trials trimmed away
    assert empty and set(empty) == {"No leaderboard data for Update 50"}, empty
    sitemap = (update / "sitemap.xml").read_text(encoding="utf-8")
    changefreqs = re.findall(r"<changefreq>(\w+)</changefreq>", sitemap)
    assert len(changefreqs) == sitemap.count("<url>") > 5
    assert set(changefreqs) == {"yearly"}, sorted(set(changefreqs))


def test_freeze_date_is_the_latest_last_updated(archive_run):
    update = archive_run["update"]
    frozen = _latest_last_updated(update / "builds.json")
    for page in _pages(update):
        footer = _soup(page).find(id="generated-timestamp")
        assert footer["data-utc"] == frozen and footer.get_text() == frozen, page.name
    tile = _soup(update / "index.html").find(id="tile-top-time").find(attrs={"data-utc": True})
    assert tile["data-utc"] == frozen


def test_latest_last_updated_converts_to_utc():
    trials = {
        "a": {"last_updated": "2026-10-06T01:54:35.330932+00:00"},
        "b": {"last_updated": "2026-10-06T03:00:00+02:00"},   # 01:00 UTC: earlier
        "c": {"last_updated": None},
        "d": {"last_updated": "not a date"},
        "e": {},
    }
    assert PageGenerator.latest_last_updated(trials) == "2026-10-06T01:54:35Z"
    assert PageGenerator.latest_last_updated({"x": {}}) is None


def test_check_render_flags_a_sitemap_page_that_was_not_written(archive_run, tmp_path_factory):
    copy = _work_dir(tmp_path_factory, "sitemapcheck") / PREFIX
    shutil.copytree(archive_run["update"], copy, symlinks=True)
    assert regenerate_archive.check_render(copy, PREFIX) == []
    missing = next(p for p in _pages(copy) if p.name.startswith("rockgrove-"))
    missing.unlink()
    assert regenerate_archive.check_render(copy, PREFIX) == [
        f"sitemap.xml lists {missing.name}, which was not written"]


# --- the exit status, in process --------------------------------------------------


@pytest.fixture
def small_archive(tmp_path_factory, monkeypatch, caplog):
    """output/u50 in a tmp dir with one trial of two builds; returns
    (output root, update dir). Logs from the script at INFO go to caplog."""
    work = _work_dir(tmp_path_factory, "small")
    update = work / "output" / PREFIX
    update.mkdir(parents=True)
    builds = _trimmed_archive_builds(keep=("Rockgrove",), per_trial=2)
    (update / "builds.json").write_text(json.dumps(builds), encoding="utf-8")
    caplog.set_level(logging.INFO, logger="regenerate_archive")
    return work / "output", update


def _plant_old_page(update: Path, name: str, text: str) -> Path:
    """A page from an earlier run: its mtime is a day old."""
    page = update / name
    page.write_text(text, encoding="utf-8")
    old = page.stat().st_mtime - 86400
    os.utime(page, (old, old))
    return page


def test_render_error_fails_the_run(small_archive, monkeypatch, caplog):
    out_root, update = small_archive
    original = PageGenerator.generate_build_page
    failed = []

    def fail_first(self, build, *args, **kwargs):
        if not failed:
            failed.append(PageGenerator.build_page_filename(build))
            raise RuntimeError("template broke")
        return original(self, build, *args, **kwargs)

    monkeypatch.setattr(PageGenerator, "generate_build_page", fail_first)
    assert regenerate_archive.regenerate(PREFIX, out_root, clean=True) == 1
    assert failed and not (update / failed[0]).exists()
    assert "errors were logged while rendering" in caplog.text, caplog.text
    assert f"sitemap.xml lists {failed[0]}, which was not written" in caplog.text, caplog.text


def test_stale_pages_without_clean_are_kept_reported_and_checked(small_archive, caplog):
    out_root, update = small_archive
    stale = _plant_old_page(
        update, "stale-old.html",
        '<html><head><link rel="canonical" href="https://brainsnorkel.github.io/x/stale-old.html">'
        '</head><body><a href="missing-data.csv">CSV</a></body></html>')
    assert regenerate_archive.regenerate(PREFIX, out_root, clean=False) == 1
    assert stale.is_file()
    pages = _pages(update)
    assert f"wrote {len(pages) - 1} pages, removed 0, {len(pages)} pages now in" in caplog.text, caplog.text
    assert "1 pages were not written by this run (run with --clean" in caplog.text
    assert "stale-old.html: canonical ['https://brainsnorkel.github.io/x/stale-old.html']" in caplog.text
    assert "stale-old.html: links missing-data.csv, which was not written" in caplog.text
    assert "errors were logged while rendering" not in caplog.text


def test_a_render_that_writes_nothing_fails(small_archive, monkeypatch, caplog):
    out_root, update = small_archive
    monkeypatch.setattr(regenerate_archive, "render_update_pages", lambda *args: {})
    assert regenerate_archive.regenerate(PREFIX, out_root, clean=False) == 1
    assert "the render wrote no pages" in caplog.text, caplog.text


def test_generator_that_is_not_archived_stops_before_cleaning(small_archive, monkeypatch, caplog):
    out_root, update = small_archive
    orphan = update / "orphan.html"
    orphan.write_text("<html>orphan</html>", encoding="utf-8")
    monkeypatch.setattr(PageGenerator, "update_status", classmethod(lambda cls, prefix: "active"))
    assert regenerate_archive.regenerate(PREFIX, out_root, clean=True) == 1
    assert "archived=False" in caplog.text, caplog.text
    assert [p.name for p in _pages(update)] == ["orphan.html"]
    assert not (update / "sitemap.xml").exists()


# --- the current update through main.py ------------------------------------------


class _OfflinePageGenerator(PageGenerator):
    """Links the repo's static/ instead of copying it."""

    def _copy_static_assets(self):
        target = self.output_dir / "static"
        if not target.exists():
            target.symlink_to(ROOT / "static", target_is_directory=True)


@pytest.fixture(scope="module")
def current_run(tmp_path_factory):
    """The u51 fixture through main.py's --regenerate-only path."""
    from src.eso_build_o_rama.main import ESOBuildORM

    work = _work_dir(tmp_path_factory, "current")
    update = work / "output" / "u51"
    update.mkdir(parents=True)
    shutil.copy2(FIXTURE, update / "builds.json")
    app = ESOBuildORM.__new__(ESOBuildORM)   # no API client: only the page path runs
    app.update_version = "u51"
    app.page_generator = _OfflinePageGenerator(
        template_dir=str(ROOT / "templates"), output_dir=str(update),
        update_prefix="u51", update_label="Update 51", write_cards=False,
    )
    app.data_store = DataStore(builds_file=str(update / "builds.json"))
    prune_calls = []
    prune = app.page_generator.prune_social_cards
    app.page_generator.prune_social_cards = lambda: prune_calls.append(1) or prune()
    asyncio.run(app._regenerate_from_saved_builds())
    return {"app": app, "update": update, "out_root": work / "output", "prune_calls": prune_calls}


def test_main_regenerate_only_still_writes_root_pages(current_run):
    for name in ROOT_PAGES:
        assert (current_run["out_root"] / name).is_file(), name


def test_main_regenerate_only_still_prunes_cards(current_run):
    assert current_run["prune_calls"] == [1]


def test_current_update_has_no_archived_wording(current_run):
    update = current_run["update"]
    assert not current_run["app"].page_generator.archived
    pages = _pages(update)
    assert len(pages) > 10
    for page in pages:
        text = page.read_text(encoding="utf-8")
        assert "Update 51 · updated daily</span>" in text, page.name
        assert "archived" not in text.lower(), page.name
        assert "Archived. Last updated" not in text, page.name
    about = _soup(update / "about.html").get_text(" ", strip=True)
    assert "whole update so far" in about
    assert 'an up-to-date report' in about and '"what is meta right now?"' in about
    home = _soup(update / "index.html")
    assert home.find("meta", attrs={"name": "description"})["content"].endswith("builds updated daily.")
    empty = [p.get_text(" ", strip=True) for p in home.select("p.tile-empty")]
    assert empty and set(empty) == {"No leaderboard data (yet) Check back soon"}, empty
    assert "<changefreq>daily</changefreq>" in (update / "sitemap.xml").read_text(encoding="utf-8")


def test_update_status_reads_the_config():
    config = json.loads((ROOT / "data" / "update_config.json").read_text(encoding="utf-8"))
    for key, info in config["updates"].items():
        assert PageGenerator.update_status(info.get("path_prefix", key)) == info.get("status", "")
    assert PageGenerator.update_status("") == ""
    assert PageGenerator.update_status("u99") == ""
