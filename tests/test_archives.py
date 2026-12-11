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
  wording and the update's end date (a calendar date with no time zone
  conversion, rendered in a zone west of UTC; no per-trial scan times and the
  label once in the footer; the about page says "ended on <date> and is
  archived"), which the script logs. A label-less archive reads "Ended <date>".
  The script prunes the archive's static/ to what its pages and builds.json
  use (static_prune: a raw-scan oracle, check 5 green) and leaves the repo's
  static/, which the tmp copy links, untouched.
- Without an end date in the config the pages fall back to the freeze date
  (the latest last_updated) and per-trial scan times exactly as before, the
  about page says only "is archived", and the script warns; a malformed end date is refused by the script and
  ignored by the generator. The repo's end dates are pinned Mondays.
- Every reader of data/update_config.json (main.py, page_generator,
  regenerate_archive, predeploy_guard, deployment_check, game_data and the
  workflow's inline Python) tolerates the "ended" key.
- Small in-process runs for the exit status: 1 when a page fails to render,
  when stale pages without --clean have a bad canonical or CSV link, when the
  render writes nothing, or when the generator is not archived after all.
- The u51 fixture rendered through main.py's --regenerate-only path: no
  archived wording or end date, and main.py still writes the root pages and
  prunes cards.

- The committed pages of every archived update in the config: each page's
  canonical and og:url are https://esobuild.com/<prefix>/<file>, its JSON-LD
  parses and has no HTML entities, sitemap.xml lists exactly the committed
  pages but the Top Builds build pages (tldr-<build>.html, which the
  generator leaves out of every sitemap), no two pages share a <title>, and
  every same-site URL in a page's markup (src, href, srcset, CSS url(),
  og:image and twitter:image), resolved against the page's own URL as a
  browser resolves it, is a file under output/ and not in another update's
  static/ (each update's static/ is pruned to its own pages), and static/
  holds exactly what the pages and builds.json use (static_prune would delete
  nothing; archives still in NOT_YET_PRUNED are exempt until pruned). Other URLs into
  the current update and the root pages are skipped: CI generates those. A
  tmp update checks that the resolution finds a missing file however its URL
  is written.

Nothing under output/ is written: the committed u50 builds.json is read and
copied to tmp, and every render goes to a tmp directory.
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
import textwrap
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import pytest
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import deployment_check  # noqa: E402
import predeploy_guard  # noqa: E402
import regenerate_archive  # noqa: E402
from src.eso_build_o_rama.data_store import DataStore  # noqa: E402
from src.eso_build_o_rama.page_generator import PageGenerator  # noqa: E402
from src.eso_build_o_rama.static_prune import page_references, prune_update_static  # noqa: E402

SCRIPT = ROOT / "scripts" / "regenerate_archive.py"
FIXTURE = ROOT / "tests" / "fixtures" / "u51_sample_builds.json"
ARCHIVE_SOURCE = ROOT / "output" / "u50" / "builds.json"
PREFIX = "u50"
SITE = "https://esobuild.com"
KEEP_TRIALS = ("Kyne's Aegis", "Rockgrove")   # an apostrophe trial; both count for Top Builds
BUILDS_PER_TRIAL = 4
ROOT_PAGES = ("index.html", "updates.html", "sitemap-index.xml", "robots.txt", "404.html")
CONFIG = ROOT / "data" / "update_config.json"
WORKFLOW = ROOT / ".github" / "workflows" / "generate-builds.yml"
# u50's end date in data/update_config.json (the day Update 51 launched), and how
# every reader sees it whatever their time zone.
U50_ENDED, U50_ENDED_TEXT = "2026-09-28", "28 September 2026"
# Every end date in data/update_config.json: the PC launch Monday of the next
# update, bounded by the last report date of the update and the first report
# date of its successor (evidence in the PR).
REPO_END_DATES = {"u48": "2026-03-09", "u49": "2026-06-08", "u50": U50_ENDED}
# A zone west of UTC, where a midnight-UTC date read as an instant is the day
# before, and one far east of it.
WEST_TZ, EAST_TZ = "America/Los_Angeles", "Pacific/Kiritimati"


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


def _text(element) -> str:
    """element's text with every run of whitespace as one space."""
    return " ".join(element.get_text(" ").split())


def _soup(page: Path) -> BeautifulSoup:
    return BeautifulSoup(page.read_text(encoding="utf-8"), "html.parser")


# --- refusals ----------------------------------------------------------------


def _config(current="u51", active="u51", status="archived", ended=None) -> dict:
    config = {
        "current_update": current,
        "active_update": active,
        "updates": {
            "u50": {"label": "Update 50", "path_prefix": "u50", "status": status, "partition": 29},
            "u51": {"label": "Update 51", "path_prefix": "u51", "status": "active", "partition": 30},
        },
    }
    if ended is not None:
        config["updates"]["u50"]["ended"] = ended
    return config


REFUSALS = {
    # case: (config or None for the repo's, prefix, output root name, builds.json text or None, message)
    "unknown prefix": (None, "u99", "out", "valid", "is not an update"),
    "status not archived": (_config(status="pending"), "u50", "out", "valid", "not 'archived'"),
    "end date not a date": (_config(ended="28 Sep 2026"), "u50", "out", "valid", "is not a YYYY-MM-DD date"),
    "end date not a day": (_config(ended="2026-09-31"), "u50", "out", "valid", "is not a YYYY-MM-DD date"),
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


def _tree_listing(directory: Path) -> dict:
    """{path: (mode, size, mtime_ns)} for everything under directory, links not followed."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(directory):
        for name in dirnames + filenames:
            st = os.lstat(os.path.join(dirpath, name))
            out[os.path.relpath(os.path.join(dirpath, name), directory)] = (st.st_mode, st.st_size, st.st_mtime_ns)
    return out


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
    static_before = _tree_listing(ROOT / "static")   # the copy's static/ is a link to it

    env = {k: v for k, v in os.environ.items() if k not in ("ESOLOGS_ID", "ESOLOGS_SECRET")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["TZ"] = WEST_TZ   # a server-side local-time conversion of the end date shows here
    # No --output-root: the default, <repo>/output, whose absolute path has "dev" in it.
    proc = subprocess.run(
        [sys.executable, "-c", RUNNER, str(repo / "scripts" / SCRIPT.name), PREFIX, "--clean"],
        cwd=work, env=env, capture_output=True, text=True, timeout=600,
    )
    return {
        "proc": proc, "work": work, "out_root": out_root, "update": update,
        "outside": outside, "builds_before": builds_before, "static_before": static_before,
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


def test_static_is_pruned_to_what_the_pages_and_builds_json_use(archive_run):
    """The re-render prunes the archive's static/ (static_prune) to an
    independent oracle: a raw scan of its pages for static/ paths plus every
    builds.json ability_icon. Check 5 still passes and the repo's static/,
    which the stand-in repo links, is untouched."""
    proc, update = archive_run["proc"], archive_run["update"]
    assert re.search(r"pruned \d+ unused static files \(", proc.stderr), proc.stderr
    static = update / "static"
    assert static.is_dir() and not static.is_symlink()
    left = {p.relative_to(static).as_posix() for p in static.rglob("*") if p.is_file()}
    raw = set()
    for page in update.rglob("*.html"):
        raw |= set(re.findall(r"""static/([^"'\s)&]+)""", page.read_text(encoding="utf-8", errors="replace")))
    raw |= {f"icons/{stem}.png" for stem in
            re.findall(r'"ability_icon":\s*"([^"]+)"', (update / "builds.json").read_text(encoding="utf-8"))}
    repo = {p.relative_to(ROOT / "static").as_posix() for p in (ROOT / "static").rglob("*") if p.is_file()}
    assert left == raw & repo and 50 < len(left) < 400, len(left)
    assert deployment_check.DeploymentChecker(str(update)).check_5_builds_json_icons()
    assert _tree_listing(ROOT / "static") == archive_run["static_before"]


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
        assert "Archived. Update 50 ended <time" in text, page.name
        assert "Last updated" not in text, page.name
    about = _soup(update / "about.html").get_text(" ", strip=True)
    assert "so far" not in about
    assert f"Update 50 ended on {U50_ENDED_TEXT} and is archived: its trials are no longer rescanned" in about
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


def _assert_no_time_zone_conversion(element, where):
    """Nothing in element is something the pages' scripts convert to the
    reader's local time (#generated-timestamp, .trial-timestamp, data-utc)."""
    assert element.find(attrs={"data-utc": True}) is None, where
    assert element.find(id="generated-timestamp") is None, where
    assert not element.select(".trial-timestamp"), where


def test_end_date_is_shown_as_a_calendar_date(archive_run):
    assert json.loads(CONFIG.read_text(encoding="utf-8"))["updates"][PREFIX]["ended"] == U50_ENDED
    update = archive_run["update"]
    for page in _pages(update):
        soup = _soup(page)
        footer = soup.find("footer")
        ended = footer.find("time", id="update-ended")
        assert ended is not None and ended["datetime"] == U50_ENDED, page.name
        assert ended.get_text() == U50_ENDED_TEXT, page.name
        footer_text = _text(footer)
        assert f"Archived. Update 50 ended {U50_ENDED_TEXT} | Version " in footer_text, page.name
        assert footer_text.count("Update 50") == 1, footer_text   # the label once, not twice
        _assert_no_time_zone_conversion(footer, page.name)
        # No scan time anywhere: the end date is the only date an archive shows.
        _assert_no_time_zone_conversion(soup, page.name)
    home = _soup(update / "index.html")
    tile = home.find(id="tile-top-time")
    assert tile.get_text(" ", strip=True) == f"Update 50 ended {U50_ENDED_TEXT}"
    assert tile.find("time")["datetime"] == U50_ENDED
    _assert_no_time_zone_conversion(tile, "Top Builds tile")
    # The kept trials were scanned (they have last_updated), yet their tiles
    # carry no time and do not point at one.
    builds = json.loads((update / "builds.json").read_text(encoding="utf-8"))["trials"]
    assert all(builds[name].get("last_updated") for name in KEEP_TRIALS)
    assert [t.get_text() for t in home.select(".tile-time")] == [tile.get_text()]
    for link in home.select("a.tile"):
        assert "-time" not in link.get("aria-describedby", "").replace("tile-top-time", ""), link
    # The about page says when the update ended, as the same calendar date.
    about = _soup(update / "about.html").find("main") or _soup(update / "about.html")
    times = [t for t in about.find_all("time") if t.find_parent("footer") is None]
    assert [(t["datetime"], t.get_text()) for t in times] == [(U50_ENDED, U50_ENDED_TEXT)], times
    assert _text(times[0].parent).count(f"Update 50 ended on {U50_ENDED_TEXT} and is archived") == 1


def test_script_logs_the_end_date(archive_run):
    frozen = _latest_last_updated(archive_run["update"] / "builds.json")
    assert f"update ended {U50_ENDED} (last scan {frozen})" in archive_run["proc"].stderr
    assert "freeze date" not in archive_run["proc"].stderr
    assert 'has no "ended"' not in archive_run["proc"].stderr


TZ_PROBE = """
import sys
sys.path.insert(0, sys.argv[1])
from src.eso_build_o_rama.page_generator import PageGenerator
print("|".join(PageGenerator.end_date_text(d) for d in sys.argv[2:]))
"""


@pytest.mark.parametrize("zone", ["UTC", WEST_TZ, EAST_TZ])
def test_end_date_text_is_the_same_in_every_time_zone(zone):
    """end_date_text in a fresh interpreter with TZ set: a date read as a
    midnight-UTC instant and shown in local time would be a day early west of
    UTC; one read as local midnight and shown in UTC, a day early east of it."""
    env = {k: v for k, v in os.environ.items() if k not in ("ESOLOGS_ID", "ESOLOGS_SECRET")}
    env.update(TZ=zone, PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.run(
        [sys.executable, "-c", TZ_PROBE, str(ROOT), "2026-09-28", "2026-03-09", "2026-01-01"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "28 September 2026|9 March 2026|1 January 2026"


def test_parse_end_date():
    assert PageGenerator.parse_end_date("2026-06-08") == "2026-06-08"
    for bad in ("2026-6-8", "2026-02-30", "8 June 2026", "2026-06-08T00:00:00Z", "", None, 20260608):
        with pytest.raises(ValueError, match="is not a YYYY-MM-DD date"):
            PageGenerator.parse_end_date(bad)


def _config_without_end_dates(work: Path, ended=None) -> Path:
    """The repo's update_config.json with every "ended" removed (or u50's set
    to ended), written to work; returns its path."""
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    for info in config["updates"].values():
        info.pop("ended", None)
    if ended is not None:
        config["updates"][PREFIX]["ended"] = ended
    path = work / "update_config.json"
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return path


def test_without_an_end_date_the_freeze_date_is_shown(small_archive, monkeypatch, caplog):
    """No "ended" in the config: the footer and Top Builds tile show the latest
    last_updated, converted to local time by the pages' scripts, as before."""
    out_root, update = small_archive
    config = _config_without_end_dates(out_root.parent)
    monkeypatch.setattr(regenerate_archive, "CONFIG", config)
    monkeypatch.setattr(PageGenerator, "UPDATE_CONFIG", config)
    assert regenerate_archive.regenerate(PREFIX, out_root, clean=False) == 0, caplog.text
    frozen = _latest_last_updated(update / "builds.json")
    footer_line = (f'Archived. Last updated <span id="generated-timestamp" data-utc="{frozen}">'
                   f'{frozen}</span> |')
    for page in _pages(update):
        text = page.read_text(encoding="utf-8")
        assert footer_line in text, page.name
        assert "update-ended" not in text and " ended <time" not in text, page.name
        assert "| Update 50 |" in _text(_soup(page).find("footer")), page.name
    home = _soup(update / "index.html")
    tile = home.find(id="tile-top-time")
    assert tile.find(class_="trial-timestamp")["data-utc"] == frozen
    # The trial tiles keep their scan times, converted by the page script.
    scanned = json.loads((update / "builds.json").read_text(encoding="utf-8"))["trials"]["Rockgrove"]
    stamps = [s["data-utc"] for s in home.select("a.tile .tile-time .trial-timestamp")]
    assert stamps == [frozen, scanned["last_updated"]], stamps
    rockgrove = home.find("a", href=PageGenerator.trial_page_filename("Rockgrove"))
    time_id = rockgrove.find(class_="tile-time")["id"]
    assert rockgrove["aria-describedby"].split()[0] == time_id
    about = _soup(update / "about.html").get_text(" ", strip=True)
    assert "Update 50 is archived: its trials are no longer rescanned" in about
    assert "ended on" not in about
    assert f"freeze date {frozen}" in caplog.text and "update ended" not in caplog.text
    warnings = [r.getMessage() for r in caplog.records
                if r.name == "regenerate_archive" and r.levelno == logging.WARNING]
    assert any(m.startswith('u50 has no "ended" in update_config.json') for m in warnings), warnings


def test_a_malformed_end_date_is_ignored_by_the_generator(tmp_path_factory, monkeypatch, caplog):
    work = _work_dir(tmp_path_factory, "badend")
    monkeypatch.setattr(PageGenerator, "UPDATE_CONFIG", _config_without_end_dates(work, ended="Sept 28"))
    with caplog.at_level(logging.WARNING, logger="src.eso_build_o_rama.page_generator"):
        assert PageGenerator.end_date(PREFIX) is None
    assert "Ignoring the end date of u50" in caplog.text
    monkeypatch.setattr(PageGenerator, "UPDATE_CONFIG", _config_without_end_dates(work))
    assert PageGenerator.end_date(PREFIX) is None
    assert PageGenerator.update_status(PREFIX) == "archived"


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
    assert current_run["app"].page_generator.ended is None
    pages = _pages(update)
    assert len(pages) > 10
    for page in pages:
        text = page.read_text(encoding="utf-8")
        assert "Update 51 · updated daily</span>" in text, page.name
        assert "archived" not in text.lower(), page.name
        assert "Archived. Last updated" not in text, page.name
        assert "update-ended" not in text and " ended <time" not in text, page.name
        assert 'Updated <span id="generated-timestamp" data-utc="' in text, page.name
        assert "| Update 51 |" in _text(_soup(page).find("footer")), page.name
    home = _soup(update / "index.html")
    tile = home.find(id="tile-top-time")
    assert tile.find(class_="trial-timestamp")["data-utc"]
    fixture_trials = json.loads(FIXTURE.read_text(encoding="utf-8"))["trials"]
    scanned = sum(1 for t in fixture_trials.values() if t.get("last_updated"))
    assert scanned and len(home.select("a.tile .tile-time .trial-timestamp")) == scanned + 1
    about = _soup(update / "about.html").get_text(" ", strip=True)
    assert "whole update so far" in about
    assert "ended on" not in about and "is archived" not in about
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


def test_an_end_date_on_a_live_update_is_ignored(tmp_path_factory, monkeypatch):
    """Only an archived update shows its end date."""
    work = _work_dir(tmp_path_factory, "liveend")
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    config["updates"]["u51"]["ended"] = "2026-12-07"
    (work / "update_config.json").write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(PageGenerator, "UPDATE_CONFIG", work / "update_config.json")
    pg = _OfflinePageGenerator(template_dir=str(ROOT / "templates"), output_dir=str(work / "u51"),
                               update_prefix="u51", update_label="Update 51", write_cards=False)
    assert not pg.archived and pg.ended is None
    assert "update_ended" not in pg._get_common_context()


def test_an_archive_without_a_label_says_ended(tmp_path_factory, monkeypatch):
    """No update_label: the footer and Top Builds tile read "Ended <date>", and a
    scanned trial's tile still carries no time."""
    work = _work_dir(tmp_path_factory, "nolabel")
    monkeypatch.setattr(PageGenerator, "UPDATE_CONFIG", _config_without_end_dates(work, ended=U50_ENDED))
    out = work / PREFIX
    out.mkdir()
    pg = _OfflinePageGenerator(template_dir=str(ROOT / "templates"), output_dir=str(out),
                               update_prefix=PREFIX, update_label="", write_cards=False)
    assert pg.archived and pg.ended == U50_ENDED
    home = _soup(Path(pg.generate_home_page({}, {"Rockgrove": {"last_updated": "2026-12-09T23:27:00Z"}})))
    footer = _text(home.find("footer"))
    assert f"Archived. Ended {U50_ENDED_TEXT} | Version " in footer, footer
    assert home.find(id="tile-top-time").get_text(" ", strip=True) == f"Ended {U50_ENDED_TEXT}"
    _assert_no_time_zone_conversion(home, "label-less home page")


# --- readers of data/update_config.json ---------------------------------------------


def test_the_repo_config_end_dates():
    """Only archived updates carry "ended"; each is a YYYY-MM-DD date and they
    rise in update order. u48, u49 and u50 have one."""
    updates = json.loads(CONFIG.read_text(encoding="utf-8"))["updates"]
    ended = {key: info["ended"] for key, info in updates.items() if "ended" in info}
    assert {"u48", "u49", "u50"} <= set(ended), ended
    assert {key: ended[key] for key in REPO_END_DATES} == REPO_END_DATES
    for key, value in ended.items():
        assert updates[key]["status"] == "archived", key
        assert PageGenerator.parse_end_date(value) == value, key
        assert datetime.strptime(value, "%Y-%m-%d").weekday() == 0, f"{key} ended {value}: not a Monday"
    assert list(ended.values()) == sorted(ended.values())
    for key in ended:
        assert PageGenerator.end_date(updates[key].get("path_prefix", key)) == ended[key]


def test_config_readers_tolerate_the_end_date():
    from src.eso_build_o_rama.game_data import GameData
    from src.eso_build_o_rama.main import ESOBuildORM

    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    assert any("ended" in info for info in config["updates"].values())
    for key, info in config["updates"].items():
        assert ESOBuildORM.partition_for(config, key) == info["partition"], key
        assert PageGenerator.update_status(info.get("path_prefix", key)) == info["status"], key
        assert predeploy_guard.update_prefix(config, key) == info.get("path_prefix", key), key
    current = config["updates"][config["current_update"]].get("path_prefix", config["current_update"])
    assert deployment_check.current_update_prefix(CONFIG) == current
    assert deployment_check.config_prefix(config, "active_update") == predeploy_guard.update_prefix(
        config, config["active_update"])
    assert GameData._configured_update() == config["current_update"]


def _workflow_config_snippets():
    """The inline Python in generate-builds.yml that reads data/update_config.json:
    the python3 -c one-liners and the python3 heredocs."""
    text = WORKFLOW.read_text(encoding="utf-8")
    one_liners = re.findall(r'python3 -c "([^"]*update_config\.json[^"]*)"', text)
    heredocs = [textwrap.dedent(body) for body in
                re.findall(r"python3 << 'EOF'\n(.*?)\n[ \t]*EOF\n", text, re.S)
                if "update_config.json" in body]
    return one_liners, heredocs


def test_workflow_inline_python_tolerates_the_end_date():
    """Run against the repo config (it has "ended" keys) from the repo root, as
    the workflow does. The heredoc only lists output/<prefix>/ directories."""
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    assert any("ended" in info for info in config["updates"].values())
    one_liners, heredocs = _workflow_config_snippets()
    assert len(one_liners) >= 2 and heredocs, (one_liners, heredocs)
    env = {k: v for k, v in os.environ.items() if k not in ("ESOLOGS_ID", "ESOLOGS_SECRET")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    outputs = []
    for code in one_liners + heredocs:
        code = code.replace("${UPDATE_VERSION}", "u49")
        proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0 and "Traceback" not in proc.stderr, (code, proc.stderr)
        outputs.append(proc.stdout.strip())
    assert config["current_update"] in outputs and "u49" in outputs, outputs



# --- the committed archives ------------------------------------------------------
#
# The pages committed under output/<prefix>/ for every update the config marks
# archived (in a checkout, the files on disk are the committed ones). Each
# check is a function of (update directory, prefix) that returns its problems,
# so it can be pointed at another tree, e.g. an export of an older commit.

JSON_LD = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S)
HTML_ENTITY = re.compile(r"&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);")
HEAD_END = re.compile(r"</head\s*>", re.I)


def _archived_prefixes(config: Path = CONFIG) -> list:
    updates = json.loads(config.read_text(encoding="utf-8")).get("updates", {})
    return sorted(info.get("path_prefix") or key for key, info in updates.items()
                  if info.get("status") == "archived")


ARCHIVED = _archived_prefixes()

_HEADS = {}


def _committed_heads(update_dir: Path) -> dict:
    """{page name: (canonical hrefs, og:url contents, titles, JSON-LD block texts)}
    for every top-level .html file (regular files only) in update_dir, read once."""
    key = str(update_dir)
    if key not in _HEADS:
        heads = {}
        for page in _pages(update_dir):
            text = page.read_text(encoding="utf-8")
            end = HEAD_END.search(text)
            head = BeautifulSoup(text[:end.end()] if end else text, "html.parser")
            heads[page.name] = (
                [t.get("href") for t in head.find_all("link", rel="canonical")],
                [t.get("content") for t in head.find_all("meta", attrs={"property": "og:url"})],
                [" ".join(t.get_text().split()) for t in head.find_all("title")],
                JSON_LD.findall(text),
            )
        _HEADS[key] = heads
    return _HEADS[key]


def _url_problems(update_dir: Path, prefix: str) -> list:
    """Every page's canonical is SITE/<prefix>/<file>, and its og:url the same."""
    heads = _committed_heads(update_dir)
    if not heads:
        return [f"no pages in {update_dir}"]
    problems = []
    for name, (canonicals, og_urls, _titles, _blocks) in sorted(heads.items()):
        want = f"{SITE}/{prefix}/{name}"
        if canonicals != [want]:
            problems.append(f"{name}: canonical {canonicals}, want [{want!r}]")
        if og_urls != [want]:
            problems.append(f"{name}: og:url {og_urls}, want [{want!r}]")
    return problems


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _json_ld_problems(update_dir: Path, prefix: str) -> list:
    """Every page has JSON-LD; every block parses as JSON and has no HTML entity
    (&#39;, &amp;, ...) in its source or in any of its strings."""
    problems = []
    for name, (_canonicals, _og_urls, _titles, blocks) in sorted(_committed_heads(update_dir).items()):
        if not blocks:
            problems.append(f"{name}: no JSON-LD")
        for n, block in enumerate(blocks, 1):
            try:
                data = json.loads(block)
            except ValueError as e:
                problems.append(f"{name}: JSON-LD block {n} is not JSON: {e}")
                continue
            entities = set(HTML_ENTITY.findall(block))
            for text in _strings(data):
                entities.update(HTML_ENTITY.findall(text))
            if entities:
                problems.append(f"{name}: JSON-LD block {n} has HTML entities {sorted(entities)}")
    return problems


def _not_in_sitemap(names) -> set:
    """The pages the generator leaves out of sitemap.xml (generate_sitemap lists
    home, about, Top Builds, the Build Finder, the trial pages and the stored
    builds' pages): the Top Builds build pages, tldr-<build>.html."""
    return {name for name in names if name.startswith("tldr-") and name != PageGenerator.TOP_BUILDS_FILE}


def _sitemap_problems(update_dir: Path, prefix: str) -> list:
    """sitemap.xml's <loc>s are SITE/<prefix>/<file> URLs of exactly the committed
    pages, apart from _not_in_sitemap."""
    base = f"{SITE}/{prefix}/"
    pages = set(_committed_heads(update_dir))
    locs = [html.unescape(loc) for loc in
            re.findall(r"<loc>([^<]*)</loc>", (update_dir / "sitemap.xml").read_text(encoding="utf-8"))]
    problems = [f"sitemap.xml lists {loc}, which is not a page under {base}"
                for loc in locs if not loc.startswith(base) or "/" in loc[len(base):]]
    listed = {loc[len(base):] for loc in locs if loc.startswith(base)}
    want = pages - _not_in_sitemap(pages)
    problems += [f"sitemap.xml lists {name}, which is not committed" for name in sorted(listed - pages)]
    problems += [f"sitemap.xml omits {name}" for name in sorted(want - listed)]
    problems += [f"sitemap.xml lists {name}, a Top Builds build page" for name in sorted(listed & _not_in_sitemap(pages))]
    return problems


def _title_problems(update_dir: Path, prefix: str) -> list:
    """Every page has one <title>, and no two pages of the archive share one."""
    by_title, problems = {}, []
    for name, (_canonicals, _og_urls, titles, _blocks) in sorted(_committed_heads(update_dir).items()):
        if len(titles) != 1 or not titles[0]:
            problems.append(f"{name}: titles {titles}")
            continue
        by_title.setdefault(titles[0], []).append(name)
    problems += [f"title {title!r} on {len(names)} pages: {names[:3]}"
                 for title, names in sorted(by_title.items()) if len(names) > 1]
    return problems


def _current_prefix(config: Path = CONFIG) -> str:
    cfg = json.loads(config.read_text(encoding="utf-8"))
    return predeploy_guard.update_prefix(cfg, cfg["current_update"])


def _asset_problems(update_dir: Path, prefix: str) -> list:
    """Every same-site URL a page references (static_prune.page_references),
    resolved against the page's own URL as a browser resolves it, is a file
    under the output root (a directory URL means its index.html), and none is
    in another update's static/: each update's static/ holds only what its own
    pages and builds.json use (static_prune), so such a file can disappear with
    no test of that update noticing. Other URLs into the current update and the
    root pages are not checked: CI generates those on every run. This is what
    makes it safe to stop publishing files no page references (the root
    static/ copy, an update's unused icons)."""
    out, current, problems = update_dir.parent, _current_prefix(), {}
    for page in _pages(update_dir):
        base = f"{SITE}/{prefix}/{page.name}"
        for ref in page_references(page.read_text(encoding="utf-8")):
            url = urlsplit(urljoin(base, ref))
            if f"{url.scheme}://{url.netloc}" != SITE:
                continue
            path = unquote(url.path)
            if path.endswith("/"):
                path += "index.html"
            rel = path.lstrip("/")
            parts = rel.split("/")
            if len(parts) > 2 and parts[1] == "static" and parts[0] != prefix:
                problems.setdefault(path, (page.name, "is in another update's static/"))
            elif parts[0] == current or rel in ROOT_PAGES:
                continue
            elif not (out / rel).is_file():   # follows symlinks, as the upload's tar does
                problems.setdefault(path, (page.name, f"is not a file under {out}"))
    return [f"{path} (first referenced by {name}) {why}" for path, (name, why) in sorted(problems.items())]


# Archives whose static/ is still the full copy of the repo's: each is pruned in
# its own deploy (GitHub Pages syncs about 1,600 deletions in minutes) and then
# leaves this set; test_not_yet_pruned_archives_are_unpruned keeps it honest.
NOT_YET_PRUNED = {"u48", "u49"}


def _static_problems(update_dir: Path, prefix: str) -> list:
    """static/ holds exactly what the pages and builds.json use: static_prune
    would delete nothing and finds nothing missing. Catches a re-render whose
    prune was skipped and files added by hand, which would publish unseen."""
    if prefix in NOT_YET_PRUNED:
        return []
    result = prune_update_static(update_dir, prefix, dry_run=True)
    if result.skipped:
        return [f"static_prune refuses: {result.skipped}"]
    return ([f"static/{rel} is used by no page and no builds.json ability_icon" for rel in result.removed]
            + [f"static/{rel} is used but not committed" for rel in result.missing])


COMMITTED_ARCHIVE_CHECKS = {
    "canonical_and_og_url": _url_problems,
    "json_ld": _json_ld_problems,
    "sitemap": _sitemap_problems,
    "unique_titles": _title_problems,
    "referenced_files_exist": _asset_problems,
    "static_holds_only_what_is_used": _static_problems,
}


def test_the_config_archives_the_committed_updates():
    assert {"u48", "u49", "u50"} <= set(ARCHIVED), ARCHIVED
    for prefix in ARCHIVED:
        assert (ROOT / "output" / prefix / "sitemap.xml").is_file(), prefix


def test_not_yet_pruned_archives_are_unpruned():
    """An archive leaves NOT_YET_PRUNED in the commit that prunes it."""
    assert NOT_YET_PRUNED <= set(ARCHIVED), NOT_YET_PRUNED
    for prefix in sorted(NOT_YET_PRUNED):
        assert prune_update_static(ROOT / "output" / prefix, prefix, dry_run=True).removed, prefix


@pytest.mark.parametrize("check", sorted(COMMITTED_ARCHIVE_CHECKS))
@pytest.mark.parametrize("prefix", ARCHIVED)
def test_committed_archive(prefix, check):
    problems = COMMITTED_ARCHIVE_CHECKS[check](ROOT / "output" / prefix, prefix)
    assert not problems, f"{len(problems)} problems:\n" + "\n".join(problems[:20])


def test_the_referenced_files_check_resolves_like_a_browser(tmp_path):
    """The check finds a missing file however the page spells its URL, and
    passes the forms that resolve to a file that is there."""
    current = _current_prefix()
    update = tmp_path / "u40"
    (update / "static" / "icons").mkdir(parents=True)
    (update / "cards").mkdir()
    for name in ("static/icons/here.png", "cards/page.png", "sanity's-edge.html", "index.html"):
        (update / name).write_bytes(b"x")
    (tmp_path / "shared.css").write_text("x")
    good = (
        '<html><head><meta property="og:image" content="https://esobuild.com/u40/cards/page.png">'
        '<link rel="stylesheet" href="/shared.css"><link rel="canonical" href="https://esobuild.com/u40/page.html">'
        '</head><body style="background: url(\'static/icons/here.png\')">'
        '<img src="static/icons/here.png" srcset="./static/icons/here.png 1x, static/icons/here.png 2x">'
        '<a href="sanity&#x27;s-edge.html#top">t</a><a href="./">home</a><a href="#x">x</a>'
        f'<a href="../{current}/anything.html">current</a><a href="../index.html">root</a>'
        '<a href="https://eso-hub.com/en/sets/x">hub</a><a href="mailto:a@b.c">m</a></body></html>')
    (update / "page.html").write_text(good, encoding="utf-8")
    assert _asset_problems(update, "u40") == []

    bad = ('<html><head><meta name="twitter:image" content="cards/gone.png"></head><body>'
           '<img src="../static/icons/root.png"><img src="https://esobuild.com/u40/static/icons/gone%20x.png">'
           '<div style="background:url(static/icons/css.png)"></div>'
           '<img srcset="static/icons/here.png 1x, static/icons/big.png 2x"><a href="u39-page.html">x</a>'
           f'<img src="../{current}/static/icons/here.png"><img src="../u39/static/icons/x.png"></body></html>')
    (update / "bad.html").write_text(bad, encoding="utf-8")
    missing = {problem.split(" (first referenced")[0] for problem in _asset_problems(update, "u40")}
    assert missing == {"/static/icons/root.png", "/u40/static/icons/gone x.png", "/u40/static/icons/css.png",
                       "/u40/static/icons/big.png", "/u40/cards/gone.png", "/u40/u39-page.html",
                       f"/{current}/static/icons/here.png", "/u39/static/icons/x.png"}, missing
    assert sum("another update's static/" in problem for problem in _asset_problems(update, "u40")) == 2
