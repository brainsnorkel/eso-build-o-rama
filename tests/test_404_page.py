"""
The root 404.html (bead eso-build-o-rama-lwy): PageGenerator.generate_404_page.

GitHub Pages serves output/404.html, with HTTP 404, for every missing path. Its
script maps the path to the closest page that exists. Checked here, on a tmp
output root holding the u51 fixture's real render, the committed u48 archive
(the legacy root pages' copies) and a planted u50 with only some pages:

- the render-time map: every rendered build page's name maps to its trial page
  and boss anchor (which exists on that page), every tldr page to Top Builds,
  every u48 page name at the root to its /u48/ copy;
- the real script (extracted from the rendered page, run with node): the same
  mappings, plus every target existing on disk, never moving back to a missing
  page (no loop), and no mapping for JSON or other non-page paths;
- noindex, root-relative links, the existing text guards, no sitemap entry;
- main.py calls generate_404_page in both root-page blocks, and
  scripts/regenerate_archive.py (archives only) writes no 404.html.

No ESO Logs API calls: everything renders from the fixture and committed data.
"""

import ast
import json
import logging
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

import pytest
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import regenerate_archive  # noqa: E402
from src.eso_build_o_rama.build_analyzer import BuildAnalyzer  # noqa: E402
from src.eso_build_o_rama.data_store import DataStore  # noqa: E402
from src.eso_build_o_rama.page_generator import PageGenerator  # noqa: E402
from test_page_render import FORBIDDEN_TEXT, JSON_LD_RE, NEW_TAB_LINK_RE, TD_RE  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "u51_sample_builds.json"
LEGACY = ROOT / "output" / "u48"
SCRIPT_RE = re.compile(r'<script id="not-found-script">(.*?)</script>', re.DOTALL)

# Runs the page's own script in a fresh context (no document: the DOM part is
# skipped) and prints the target for each path given on stdin as JSON.
NODE_RUNNER = r"""
const fs = require("fs"), vm = require("vm");
const html = fs.readFileSync(process.argv[process.argv.length - 1], "utf8");  // node -e: argv[1]
const m = /<script id="not-found-script">([\s\S]*?)<\/script>/.exec(html);
const ctx = {};
vm.runInNewContext(m[1], ctx);
const paths = JSON.parse(fs.readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(paths.map(p => ctx.notFoundTarget(p, ctx.NOT_FOUND_MAP))));
"""


def _node() -> Optional[str]:
    return shutil.which("node") or next(
        (p for p in ("/opt/homebrew/bin/node", "/usr/local/bin/node") if Path(p).is_file()), None)


class _OfflinePageGenerator(PageGenerator):
    """Links the repo's static/ instead of copying it."""

    def _copy_static_assets(self):
        target = self.output_dir / "static"
        if not target.exists():
            target.symlink_to(ROOT / "static", target_is_directory=True)


def _output_root(tmp_path_factory) -> Path:
    """A tmp output root whose path has no 'dev' in it (that is development mode)."""
    base = tmp_path_factory.mktemp("notfound")
    while "dev" in str(base).lower():
        base = Path(tempfile.mkdtemp(prefix="notfound-", dir="/tmp"))
    return base / "output"


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    """u51: the fixture rendered as main.py --regenerate-only does; u48: the
    committed archive (symlinked, read only); u50: index.html and rockgrove.html
    only (an archive that never generated most trial pages); then the root pages."""
    out = _output_root(tmp_path_factory)
    update = out / "u51"
    update.mkdir(parents=True)
    shutil.copy2(FIXTURE, update / "builds.json")
    pg = _OfflinePageGenerator(template_dir=str(ROOT / "templates"), output_dir=str(update),
                               update_prefix="u51", update_label="Update 51", write_cards=False)
    pg.is_develop = False
    store = DataStore(builds_file=str(update / "builds.json"))
    builds = store.get_all_builds()
    aggregated = BuildAnalyzer().aggregate_builds_across_trials(builds)
    pg.generate_tldr_summary_page(aggregated, builds, "1.0.0")
    tldr = []
    for role_builds in aggregated.values():
        for build in role_builds:
            pg.generate_aggregated_build_page(build, "unknown", "1.0.0")
            tldr.append(f"tldr-{build.build_slug}.html")
    pg.generate_all_pages(builds, "unknown", store.get_trials_metadata(), "1.0.0", aggregated)

    (out / "u48").symlink_to(LEGACY, target_is_directory=True)   # committed: always present
    (out / "u50").mkdir()
    for name in ("index.html", "rockgrove.html"):
        (out / "u50" / name).write_text("<html>planted</html>", encoding="utf-8")

    pg.generate_router_page("1.0.0")
    pg.generate_updates_page("1.0.0")
    pg.generate_sitemap_index("1.0.0")
    path = Path(pg.generate_404_page("1.0.0"))
    html = path.read_text(encoding="utf-8")
    nf_map = pg._not_found_map()
    return {"out": out, "pg": pg, "builds": builds, "tldr": sorted(set(tldr)),
            "path": path, "html": html, "map": nf_map}


def _targets(page: Path, paths: List[str]) -> List[Optional[Dict[str, str]]]:
    node = _node()
    if node is None:
        pytest.skip("node is not installed: the 404 page's script cannot be run")
    proc = subprocess.run([node, "-e", NODE_RUNNER, str(page)], input=json.dumps(paths),
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _file_of(out: Path, href: str) -> Path:
    return out / href.split("#")[0].lstrip("/")


def _expected_build_target(build) -> str:
    return (f"/u51/{PageGenerator.trial_page_filename(build.trial_name)}"
            f"#{PageGenerator._boss_anchor(build.boss_name)}")


# --- the page ----------------------------------------------------------------------


def test_written_to_the_site_root_not_the_update(site):
    assert site["path"] == site["out"] / "404.html"
    assert not (site["out"] / "u51" / "404.html").exists()


def test_noindex_and_no_canonical(site):
    soup = BeautifulSoup(site["html"], "html.parser")
    robots = soup.find("meta", attrs={"name": "robots"})
    assert robots is not None and "noindex" in robots["content"]
    assert soup.find("link", rel="canonical") is None
    assert soup.find("meta", attrs={"http-equiv": "refresh"}) is None   # the script decides


def test_every_link_and_asset_is_root_relative(site):
    soup = BeautifulSoup(site["html"], "html.parser")
    refs = [t.get("href") for t in soup.find_all(["a", "link"]) if t.get("href")]
    refs += [t.get("src") for t in soup.find_all(["script", "img"]) if t.get("src")]
    assert refs
    assert all(r.startswith("/") and not r.startswith("//") for r in refs), refs
    hrefs = [a["href"] for a in soup.select("main ul a")]
    assert hrefs == ["/u51/index.html", "/u51/build-finder.html", "/updates.html"]
    for href in hrefs:
        assert _file_of(site["out"], href).is_file(), href


def test_passes_the_text_guards(site):
    html = site["html"]
    for pattern, what in FORBIDDEN_TEXT:
        assert not pattern.search(html), what
    assert all("data-label=" in td for td in TD_RE.findall(html))
    for attrs, inner in NEW_TAB_LINK_RE.findall(html):
        assert "(opens in new tab)" in inner or "(opens in new tab)" in attrs
    for block in JSON_LD_RE.findall(html):
        json.loads(block)


def test_not_in_any_sitemap(site):
    out = site["out"]
    for sitemap in (out / "sitemap-index.xml", out / "u51" / "sitemap.xml"):
        assert "404" not in sitemap.read_text(encoding="utf-8"), sitemap


def test_development_links_carry_the_project_path(site, tmp_path):
    """Dev mode's site root is the github.io project page, under /eso-build-o-rama/."""
    pg = site["pg"]
    update = tmp_path / "output" / "u51"
    update.mkdir(parents=True)
    dev = _OfflinePageGenerator(template_dir=str(ROOT / "templates"), output_dir=str(update),
                                update_prefix="u51", update_label="Update 51", write_cards=False)
    dev.is_develop = True
    for name in pg._not_found_map()["updates"]["u51"]["pages"]:
        shutil.copy2(site["out"] / "u51" / name, update / name)
    page = Path(dev.generate_404_page("1.0.0"))
    soup = BeautifulSoup(page.read_text(encoding="utf-8"), "html.parser")
    assert [a["href"] for a in soup.select("main ul a")][0] == "/eso-build-o-rama/u51/index.html"
    build = site["builds"][0]
    name = PageGenerator.build_page_filename(build)
    got = _targets(page, [f"/eso-build-o-rama/u51/{name}", f"/u51/{name}"])
    assert got[0]["href"] == "/eso-build-o-rama" + _expected_build_target(build)
    assert got[1] is None   # outside the project path: not this site's page


# --- the render-time map (no node needed) --------------------------------------------


def test_map_covers_every_fixture_build_with_the_real_helpers(site):
    """Longest-prefix match of each rendered build page's name finds its own
    trial page and boss anchor, and the anchor is a section id on that page."""
    bosses = site["map"]["bosses"]
    assert [len(row[0]) for row in bosses] == sorted((len(row[0]) for row in bosses), reverse=True)
    for build in site["builds"]:
        name = PageGenerator.build_page_filename(build)
        assert (site["out"] / "u51" / name).is_file(), name
        row = next(row for row in bosses if name.startswith(row[0]))
        trial_page = PageGenerator.trial_page_filename(build.trial_name)
        anchor = PageGenerator._boss_anchor(build.boss_name)
        assert row[1:3] == [trial_page, anchor], name
        soup = BeautifulSoup((site["out"] / "u51" / trial_page).read_text(encoding="utf-8"), "html.parser")
        assert soup.find(id=anchor) is not None, f"{trial_page} has no #{anchor}"


def test_map_lists_only_pages_on_disk(site):
    updates = site["map"]["updates"]
    assert set(updates) == {"u48", "u49", "u50", "u51"}   # every active/archived update
    assert updates["u50"]["pages"] == ["index.html", "rockgrove.html"]
    assert updates["u49"]["pages"] == []
    for prefix, info in updates.items():
        for name in info["pages"]:
            assert (site["out"] / prefix / name).is_file(), (prefix, name)
    assert site["map"]["active"] == "u51"


def test_map_has_trash_builds_and_apostrophe_trials(site):
    rows = {row[0]: row for row in site["map"]["bosses"]}
    assert rows["maw-of-lorkhaj-trash-builds-"][1:3] == ["maw-of-lorkhaj.html", "trash-builds"]
    assert rows["kynes-aegis-lord-falgravn-"][1] == "kyne's-aegis.html"   # build names drop the apostrophe
    trials = {row[0]: row for row in site["map"]["trials"]}
    assert trials["sanitys-edge-"][1] == "sanity's-edge.html"


def test_map_legacy_lists_the_u48_build_and_tldr_pages(site):
    legacy = site["map"]["legacy"]
    on_disk = {p.name for p in LEGACY.glob("*.html")}
    assert legacy["prefix"] == "u48"
    assert set(legacy["pages"]) <= on_disk
    assert on_disk - set(legacy["pages"]) <= {"index.html", "about.html", "build-finder.html",
                                              "tldr-top-builds.html"} | {
        row[1] for row in site["map"]["trials"]}
    assert any(n.startswith("tldr-") for n in legacy["pages"])


# --- the page's script, run with node --------------------------------------------------


def test_dead_u51_build_pages_go_to_their_trial_page_boss_section(site):
    builds = site["builds"]
    paths = [f"/u51/{PageGenerator.build_page_filename(b)}" for b in builds]
    # A renamed build: same trial and boss, another slug.
    paths += [f"/u51/{PageGenerator.build_page_filename(b)[:-5]}-gone.html" for b in builds]
    got = _targets(site["path"], paths)
    want = [_expected_build_target(b) for b in builds] * 2
    assert [t["href"] for t in got] == want
    assert any("#trash-builds" in t["href"] for t in got)


def test_dead_tldr_pages_go_to_top_builds(site):
    paths = [f"/u51/{name}" for name in site["tldr"]] + ["/u51/tldr-no-such-build.html"]
    assert site["tldr"]
    got = _targets(site["path"], paths)
    assert {t["href"] for t in got} == {"/u51/tldr-top-builds.html"}


def test_legacy_root_urls_go_to_their_u48_copy_when_it_exists(site):
    names = site["map"]["legacy"]["pages"]
    got = _targets(site["path"], [f"/{name}" for name in names])
    assert [t["href"] for t in got] == [f"/u48/{name}" for name in names]


def test_legacy_root_urls_without_a_u48_copy_go_to_the_active_update(site):
    legacy = set(site["map"]["legacy"]["pages"])
    builds = [b for b in site["builds"] if PageGenerator.build_page_filename(b) not in legacy]
    assert builds
    paths = [f"/{PageGenerator.build_page_filename(b)}" for b in builds]
    paths += ["/tldr-no-such-build.html", "/about.html", "/build-finder.html", "/lucent-citadel.html"]
    got = _targets(site["path"], paths)
    assert [t["href"] for t in got] == [_expected_build_target(b) for b in builds] + [
        "/u51/tldr-top-builds.html", "/u51/about.html", "/u51/build-finder.html", "/u51/lucent-citadel.html"]


def test_archive_pages_move_up_when_the_trial_page_is_missing(site):
    got = _targets(site["path"], [
        "/u50/rockgrove-oaxiltso-some-old-build.html",       # u50 has rockgrove.html
        "/u50/lucent-citadel-xoryn-some-old-build.html",     # u50 never generated lucent-citadel.html
        "/u50/lucent-citadel.html",                          # a dead trial page: its update's home page
        "/u50/lucent-citadel-arcane-knot-xoryn-x.html",      # a boss not in trial_bosses.json: trial page
        "/u49/rockgrove-oaxiltso-x.html",                    # an archive with no pages on disk
    ])
    assert [t and t["href"] for t in got] == [
        "/u50/rockgrove.html#oaxiltso", "/u50/index.html", "/u50/index.html", "/u50/index.html", None]


def test_paths_that_are_not_pages_are_never_redirected(site):
    paths = ["/builds.json", "/u51/builds.json", "/u99/builds.json", "/u48/builds.json",
             "/u51/sitemap.xml", "/u51/rockgrove-data.csv", "/u51/cards/x.png", "/u51/static/x.css",
             "/", "/index.html", "/u51/", "/u51/index.html", "/u99/rockgrove-oaxiltso-x.html",
             "/no-such-page.html", "/u51/no-such-page.html", "/u51/rockgrove-oaxiltso-x.html/",
             "/%E0%A4%A.html"]
    assert _targets(site["path"], paths) == [None] * len(paths)


def test_case_and_percent_encoding(site):
    build = site["builds"][0]
    name = PageGenerator.build_page_filename(build)
    got = _targets(site["path"], [f"/U51/{name.upper()}", "/u51/kyne%27s-aegis-old.html",
                                  "/u51/kyne%27s-aegis.html"])
    assert got[0]["href"] == _expected_build_target(build)
    assert got[1] is None and got[2]["href"] == "/u51/index.html"


def test_targets_exist_and_redirects_never_loop(site):
    """Every target is a file on disk, and following targets as if each one were
    missing too always ends (only ever up the hierarchy), without revisiting."""
    out = site["out"]
    starts = [f"/u51/{PageGenerator.build_page_filename(b)}" for b in site["builds"]]
    starts += [f"/{PageGenerator.build_page_filename(b)}" for b in site["builds"]]
    starts += [f"/u51/{n}" for n in site["tldr"]] + ["/tldr-x.html", "/about.html", "/u50/lucent-citadel.html",
                                                  "/u50/rockgrove-oaxiltso-x.html", "/rockgrove.html"]
    for start in starts:
        seen, path = [start], start
        for _ in range(6):
            target = _targets(site["path"], [path])[0]
            if target is None:
                break
            assert _file_of(out, target["href"]).is_file(), (start, target)
            path = target["href"].split("#")[0]
            assert path not in seen, f"loop: {seen + [path]}"
            seen.append(path)
        else:
            pytest.fail(f"no end: {seen}")


# --- callers -------------------------------------------------------------------------


def _calls(node: ast.AST) -> List[str]:
    return [n.func.attr for n in ast.walk(node)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]


def test_main_writes_the_404_page_in_both_root_page_blocks():
    tree = ast.parse((ROOT / "src" / "eso_build_o_rama" / "main.py").read_text(encoding="utf-8"))
    tries = [n for n in ast.walk(tree) if isinstance(n, ast.Try)
             and "generate_router_page" in _calls(ast.Module(body=n.body, type_ignores=[]))]
    # The innermost ones: an outer try around the whole run also contains the call.
    blocks = [n for n in tries if not any(o is not n and o in ast.walk(n) for o in tries)]
    assert len(blocks) == 2   # the scan path and _regenerate_from_saved_builds
    for block in blocks:
        calls = _calls(ast.Module(body=block.body, type_ignores=[]))
        assert "generate_404_page" in calls
        assert calls.index("generate_404_page") > calls.index("generate_router_page")


def test_main_regenerate_only_writes_the_404_page(tmp_path_factory):
    import asyncio
    from src.eso_build_o_rama.main import ESOBuildORM

    out = _output_root(tmp_path_factory)
    update = out / "u51"
    update.mkdir(parents=True)
    shutil.copy2(FIXTURE, update / "builds.json")
    app = ESOBuildORM.__new__(ESOBuildORM)   # no API client: only the page path runs
    app.update_version = "u51"
    app.page_generator = _OfflinePageGenerator(
        template_dir=str(ROOT / "templates"), output_dir=str(update),
        update_prefix="u51", update_label="Update 51", write_cards=False)
    app.page_generator.is_develop = False
    app.data_store = DataStore(builds_file=str(update / "builds.json"))
    asyncio.run(app._regenerate_from_saved_builds())
    page = (out / "404.html").read_text(encoding="utf-8")
    assert '<meta name="robots" content="noindex">' in page
    assert "/u51/build-finder.html" in page


def test_regenerate_archive_writes_no_404_page(tmp_path_factory, monkeypatch, caplog):
    out = _output_root(tmp_path_factory)
    update = out / "u50"
    update.mkdir(parents=True)
    data = json.loads((ROOT / "output" / "u50" / "builds.json").read_text(encoding="utf-8"))
    data["trials"] = {"Rockgrove": dict(data["trials"]["Rockgrove"])}
    data["trials"]["Rockgrove"]["builds"] = data["trials"]["Rockgrove"]["builds"][:2]
    (update / "builds.json").write_text(json.dumps(data), encoding="utf-8")
    calls = []
    monkeypatch.setattr(PageGenerator, "generate_404_page", lambda self, *a, **k: calls.append(1))
    caplog.set_level(logging.INFO, logger="regenerate_archive")
    assert regenerate_archive.regenerate("u50", out, clean=True) == 0, caplog.text
    assert calls == []
    assert not (out / "404.html").exists() and not (out.parent / "404.html").exists()
    assert not (update / "404.html").exists()


# --- review fixes: archived boss names, the cancellable redirect, the self-link guard ----


def test_archived_bosses_missing_from_trial_bosses_keep_their_anchor(site):
    """u48's Lucent Citadel has a boss trial_bosses.json no longer lists
    ("Arcane Knot/Xoryn"): the map reads it from the u48 trial page on disk."""
    rows = {row[0]: row for row in site["map"]["bosses"]}
    assert rows["lucent-citadel-arcane-knot-xoryn-"][1:5] == [
        "lucent-citadel.html", "arcane-knot-xoryn", "Lucent Citadel", "Arcane Knot/Xoryn"]
    got = _targets(site["path"], ["/u48/lucent-citadel-arcane-knot-xoryn-x.html",
                                  "/u50/lucent-citadel-arcane-knot-xoryn-x.html"])
    assert [t["href"] for t in got] == ["/u48/lucent-citadel.html#arcane-knot-xoryn", "/u50/index.html"]


def test_every_u48_build_page_maps_to_a_section_on_its_trial_page(site):
    """Every committed u48 build page's name, by longest prefix, finds a boss
    row whose anchor is a section id on the u48 trial page it names. (u48 also
    holds a few test-/unknown- pages of no trial: those go to the home page.)"""
    bosses = site["map"]["bosses"]
    trials = tuple(row[0] for row in site["map"]["trials"])
    ids: Dict[str, set] = {}
    names = [n for n in site["map"]["legacy"]["pages"] if n.startswith(trials)]
    assert len(names) > 100
    for name in names:
        row = next((row for row in bosses if name.startswith(row[0])), None)
        assert row is not None and row[2], name
        if row[1] not in ids:
            soup = BeautifulSoup((LEGACY / row[1]).read_text(encoding="utf-8"), "html.parser")
            ids[row[1]] = {tag["id"] for tag in soup.find_all(id=True)}
        assert row[2] in ids[row[1]], f"{name}: {row[1]} has no #{row[2]}"


# Runs notFoundRedirect against a minimal fake DOM: reports the timers set, which
# were cleared, the live region's text, the Stay row, focus and any replace().
DOM_RUNNER = r"""
const fs = require("fs"), vm = require("vm");
const html = fs.readFileSync(process.argv[process.argv.length - 1], "utf8");
const m = /<script id="not-found-script">([\s\S]*?)<\/script>/.exec(html);
const ctx = {};
vm.runInNewContext(m[1], ctx);
const runs = JSON.parse(fs.readFileSync(0, "utf8"));
const results = runs.map(({path, click}) => {
  let focused = null;
  const text = t => ({get textContent() { return t; }});
  function el() {
    return {hidden: false, children: [], attrs: {}, listeners: {}, own: "",
      setAttribute(k, v) { this.attrs[k] = v; },
      appendChild(c) { this.children.push(c); },
      addEventListener(type, f) { this.listeners[type] = f; },
      focus() { focused = this; },
      get textContent() { return this.own + this.children.map(c => c.textContent).join(""); },
      set textContent(v) { this.children = []; this.own = v; }};
  }
  const nodes = {"nf-target": el(), "nf-stay-row": el(), "nf-stay": el()};
  nodes["nf-stay-row"].hidden = true;
  const doc = {getElementById: id => nodes[id], createElement: () => el(), createTextNode: text};
  const timers = [], cleared = [], replaced = [];
  const win = {location: {pathname: path, replace: href => replaced.push(href)},
    setTimeout(f, ms) { timers.push({f, ms}); return timers.length; },
    clearTimeout(id) { cleared.push(id); }};
  const target = ctx.notFoundRedirect(doc, win, ctx.NOT_FOUND_MAP);
  if (click) nodes["nf-stay"].listeners.click();
  timers.forEach((t, i) => { if (!cleared.includes(i + 1)) t.f(); });
  const status = nodes["nf-target"];
  return {target, delays: timers.map(t => t.ms), cleared: cleared.length, replaced,
          status: status.textContent, rowHidden: nodes["nf-stay-row"].hidden,
          focusedLink: focused !== null && focused === status.children[1],
          linkHref: status.children.length ? status.children[1].attrs.href : null};
});
process.stdout.write(JSON.stringify(results));
"""


def _redirects(page: Path, runs: List[Dict]) -> List[Dict]:
    node = _node()
    if node is None:
        pytest.skip("node is not installed: the 404 page's script cannot be run")
    proc = subprocess.run([node, "-e", DOM_RUNNER, str(page)], input=json.dumps(runs),
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_the_status_region_starts_empty_and_shown_with_a_hidden_stay_button(site):
    """A live region announces content added to it, not a region unhidden
    already full: it is in the page, empty, from the start."""
    soup = BeautifulSoup(site["html"], "html.parser")
    status = soup.find(id="nf-target")
    assert status["role"] == "status" and not status.has_attr("hidden")
    assert status.get_text(strip=True) == "" and not status.find_all(True)
    row = soup.find(id="nf-stay-row")
    assert row.has_attr("hidden")
    button = row.find("button", id="nf-stay")
    assert button["type"] == "button" and button.get_text(strip=True) == "Stay on this page"


def test_the_redirect_waits_and_the_stay_button_cancels_it(site):
    build = site["builds"][0]
    dead = f"/u51/{PageGenerator.build_page_filename(build)}"
    want = _expected_build_target(build)
    left, stayed, plain = _redirects(site["path"], [
        {"path": dead, "click": False}, {"path": dead, "click": True},
        {"path": "/u99/builds.json", "click": False}])

    assert left["delays"] and min(left["delays"]) >= 5000   # time to read it and reach the button
    assert left["replaced"] == [want] and left["cleared"] == 0
    assert left["status"].startswith("Taking you to ") and left["linkHref"] == want
    assert left["rowHidden"] is False

    assert stayed["cleared"] == len(stayed["delays"]) and stayed["replaced"] == []
    assert stayed["status"].startswith("Staying here.") and stayed["linkHref"] == want
    assert stayed["rowHidden"] is True and stayed["focusedLink"] is True

    assert plain["target"] is None and plain["delays"] == [] and plain["replaced"] == []
    assert plain["status"] == "" and plain["rowHidden"] is True


def test_a_target_equal_to_the_missing_path_is_never_used(site, tmp_path):
    """The self-link guard: no real map reaches it today (every step moves up),
    so a crafted map whose boss row names the missing page itself pins it."""
    nf_map = json.loads(json.dumps(site["map"]))
    name = "rockgrove-oaxiltso-x.html"
    nf_map["bosses"] = [["rockgrove-oaxiltso-", name, "", "Rockgrove", "Oaxiltso"]] + nf_map["bosses"]
    nf_map["updates"]["u51"]["pages"] = nf_map["updates"]["u51"]["pages"] + [name]
    script = SCRIPT_RE.search(site["html"]).group(1)
    page = tmp_path / "404.html"
    script, n = re.subn(r"^var NOT_FOUND_MAP = .*;$", lambda _: f"var NOT_FOUND_MAP = {json.dumps(nf_map)};",
                        script, count=1, flags=re.M)
    assert n == 1
    page.write_text(f'<script id="not-found-script">{script}</script>', encoding="utf-8")
    got = _targets(page, [f"/u51/{name}", "/u51/rockgrove-oaxiltso-y.html"])
    assert got[0] is None
    assert got[1]["href"] == f"/u51/{name}"   # another missing page may still go there
