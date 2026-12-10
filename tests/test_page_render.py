"""
Render smoke tests for the trial and build pages (beads eso-build-o-rama-nww.7).

Pages are rendered offline from saved builds.json data (no ESO Logs API),
mirroring main.py::_regenerate_from_saved_builds: the TL;DR page, the tldr-*
aggregated build pages, then generate_all_pages. The checks guard the markup
that the deployment check, the UI refresh spec and the owner's requests rely on.

Datasets:
- tests/fixtures/u51_sample_builds.json: 8 u51 builds, all_players trimmed to
  2-3 players (the best player first). Chosen to cover a pure build with a
  padded line, a subclassed build, a build with no class skill slotted,
  anonymous ('nil') best and other players, a best player's mythic that other
  players do not wear, a healer and two tanks, the "DragonKnight" casing, an
  empty mundus and back bar, an apostrophe trial and boss, a '/' boss and
  trash. class_masteries was added by hand: two names on the Varlariel
  Nightblade, [] on the Maw of Lorkhaj trash Nightblade, absent elsewhere.
  Every page is checked.
- output/u48, u49, u50 builds.json (frozen archives, tracked in git): every
  page is rendered; trial and tldr pages are checked in full, build pages on a
  deterministic sample, and cheap text checks run over every page.

Text is compared as a browser joins it: no separator is inserted between
elements (see _text), so words glued together by the markup fail the checks.
"""

import collections
import copy
import html
import json
import logging
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List

import pytest
from bs4 import BeautifulSoup
from jinja2 import Undefined

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from src.eso_build_o_rama.build_analyzer import BuildAnalyzer  # noqa: E402
from src.eso_build_o_rama.data_store import DataStore  # noqa: E402
from src.eso_build_o_rama.game_data import GameData  # noqa: E402
from src.eso_build_o_rama.models import CommonBuild, PlayerBuild  # noqa: E402
from src.eso_build_o_rama.page_generator import PageGenerator  # noqa: E402
from deployment_check import DeploymentChecker  # noqa: E402
from predeploy_guard import main as predeploy_guard  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "u51_sample_builds.json"
ARCHIVES = ("u48", "u49", "u50")
DATASETS = ("fixture",) + ARCHIVES
BUILD_SAMPLE = 25
ESOLOGS = "https://www.esologs.com/"
NON_BUILD_PAGES = {"index.html", "about.html", "build-finder.html", "tldr-top-builds.html"}

# Gear slots shown on the build page, with the labels the spec asks for.
# Slots not listed here (slot_14, slot_15, backup_*) are hidden.
GEAR_SLOT_LABELS = {
    "head": "Head", "chest": "Chest", "shoulders": "Shoulders", "belt": "Belt",
    "hands": "Hands", "legs": "Legs", "feet": "Feet", "neck": "Neck",
    "ring1": "Ring 1", "ring2": "Ring 2", "main_hand": "Main hand", "off_hand": "Off hand",
    "backup_main_hand": "Back bar main hand", "backup_off_hand": "Back bar off hand",
}

# A share counted over one player (the one-player rule removes it), in any of
# its forms in raw HTML: visible ("worn&nbsp;by 1&nbsp;of&nbsp;1"), title and
# sr-only text ("Worn by 1 of 1 player").
ONE_PLAYER_SHARE = re.compile(
    r"[Ww]orn(?:&nbsp;|\s|\xa0)+by(?:&nbsp;|\s|\xa0)+1(?:&nbsp;|\s|\xa0)+of(?:&nbsp;|\s|\xa0)+1(?!\d)"
)

# Text that must never reach a page: an anonymous handle, the old false
# "Showing top 10" note, the dropped Trial & Boss box, an unknown mythic count,
# the old "(1 pieces)" plural, and a one-player share.
FORBIDDEN_TEXT = [
    (re.compile(r"@nil\b", re.IGNORECASE), "'@nil' handle"),
    (re.compile(r"Showing top 10"), "'Showing top 10' note"),
    (re.compile(r"Trial (?:&amp;|&) Boss"), "'Trial & Boss' box"),
    (re.compile(r"Worn by None|None of None"), "unknown mythic count"),
    (re.compile(r"\b1 pieces\b"), "'1 pieces'"),
    (ONE_PLAYER_SHARE, "one-player share 'worn by 1 of 1'"),
]
TD_RE = re.compile(r"<td\b[^>]*>")
NEW_TAB_LINK_RE = re.compile(r'<a\b([^>]*\btarget="_blank"[^>]*)>(.*?)</a>', re.DOTALL)
JSON_LD_RE = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.DOTALL)


# --- rendering -------------------------------------------------------------


class _LogCollector(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.records: List[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)


def _recording_undefined(sink: List[str]):
    """Jinja Undefined that renders as '' (like the default) but records each print.

    PageGenerator uses the lenient default, so a typo in a template renders as an
    empty string; this makes such a typo visible to the tests.
    """

    class RecordingUndefined(Undefined):
        __slots__ = ()

        def __str__(self):
            sink.append(self._undefined_message)
            return ""

    return RecordingUndefined


class _OfflinePageGenerator(PageGenerator):
    """PageGenerator that links the repo's static/ instead of copying it (75 MB per render)."""

    def _copy_static_assets(self):
        target = self.output_dir / "static"
        if not target.exists():
            target.symlink_to(ROOT / "static", target_is_directory=True)


@dataclass
class Rendered:
    name: str
    out: Path
    pg: PageGenerator
    builds: List[CommonBuild]
    aggregated: Dict[str, List[CommonBuild]]
    build_pages: Dict[str, CommonBuild]  # filename -> build whose page is on disk (last written wins)
    tldr_pages: Dict[str, CommonBuild]
    log_records: List[logging.LogRecord]
    undefined: List[str]
    _soups: Dict[str, BeautifulSoup] = field(default_factory=dict)

    def __repr__(self):  # keep pytest failure output short
        return f"Rendered({self.name!r}, {len(self.builds)} builds, out={str(self.out)!r})"

    def soup(self, filename: str) -> BeautifulSoup:
        if filename not in self._soups:
            html = (self.out / filename).read_text(encoding="utf-8")
            self._soups[filename] = BeautifulSoup(html, "html.parser")
        return self._soups[filename]

    def f(self, name: str):
        """A Jinja filter registered by PageGenerator (the template interface)."""
        return self.pg.env.filters[name]


def _render(name: str, builds_path: Path, out: Path, update: str, detect_develop: bool = False) -> Rendered:
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(builds_path, out / "builds.json")  # never read an archive in place
    config = json.loads((ROOT / "data" / "update_config.json").read_text(encoding="utf-8"))
    label = config.get("updates", {}).get(update, {}).get("label", "")
    version_file = ROOT / "VERSION"
    version = version_file.read_text().strip() if version_file.exists() else "1.0.0"

    collector = _LogCollector()
    undefined: List[str] = []
    root = logging.getLogger()
    root.addHandler(collector)
    try:
        pg = _OfflinePageGenerator(
            template_dir=str(ROOT / "templates"),
            output_dir=str(out),
            update_prefix=update,
            update_label=label,
            # Cards are drawn for the 8-build fixture only: an archive has ~650
            # pages, ~25 s of drawing. Archive pages still get their card URLs.
            write_cards=(name == "fixture"),
        )
        if not detect_develop:
            pg.is_develop = False  # tmp paths could contain "dev"
        pg.env.undefined = _recording_undefined(undefined)
        store = DataStore(builds_file=str(out / "builds.json"))
        builds = store.get_all_builds()
        meta = store.get_trials_metadata()
        aggregated = BuildAnalyzer().aggregate_builds_across_trials(builds)
        pg.generate_tldr_summary_page(aggregated, builds, version)
        tldr_pages = {}
        for role_builds in aggregated.values():
            for build in role_builds:
                pg.generate_aggregated_build_page(build, "unknown", version)
                tldr_pages[f"tldr-{build.build_slug}.html"] = build
        pg.generate_all_pages(builds, "unknown", meta, version, aggregated)
    finally:
        root.removeHandler(collector)

    build_pages = {PageGenerator.build_page_filename(b): b for b in builds}
    return Rendered(name, out, pg, builds, aggregated, build_pages, tldr_pages,
                    collector.records, undefined)


def _dataset(name: str):
    if name == "fixture":
        assert FIXTURE.is_file(), f"{FIXTURE} is missing"
        return FIXTURE, "u51"
    path = ROOT / "output" / name / "builds.json"
    if not path.is_file():
        pytest.skip(f"{path} not present")
    return path, name


@pytest.fixture(scope="module", params=DATASETS)
def rendered(request, tmp_path_factory):
    path, update = _dataset(request.param)
    return _render(request.param, path, tmp_path_factory.mktemp(f"render-{request.param}"), update)


@pytest.fixture(scope="module")
def fixture_render(tmp_path_factory):
    path, update = _dataset("fixture")
    return _render("fixture", path, tmp_path_factory.mktemp("render-fixture-only"), update)


# --- helpers ---------------------------------------------------------------


def _text(tag, visible: bool = False) -> str:
    """The tag's text with whitespace collapsed and NO separator added between
    elements, so adjacent inline elements without whitespace read as one word,
    as they do in copied text and screen readers. visible=True leaves out
    .sr-only text (what a sighted user reads)."""
    if tag is None:
        return ""
    if visible:
        tag = copy.copy(tag)
        for hidden in tag.select(".sr-only"):
            hidden.decompose()
    return " ".join(tag.get_text().split())


def _report(problems: List[str], limit: int = 25) -> str:
    more = f"\n... {len(problems)} problems in total" if len(problems) > limit else ""
    return "\n".join(problems[:limit]) + more


def _trial_file(trial_name: str) -> str:
    """Trial page filename as generate_trial_page writes it (apostrophes kept)."""
    return trial_name.lower().replace(" ", "-") + ".html"


def _player_key(player) -> str:
    """Other-players key: @handle, or report and character for anonymous players
    (ESO Logs numbers anonymous players per report: 'Anonymous 5')."""
    return player.display_handle() or f"~{player.report_code or ''}|{player.character_name or ''}"


def _page_problems(soup, filename: str) -> List[str]:
    """Checks every trial and build page shares."""
    problems = []
    subtitle = soup.select_one("header p.subtitle")
    if subtitle is None or _text(subtitle) in ("", "Unknown"):
        problems.append(f"{filename}: header p.subtitle missing or empty")
    for td in soup.find_all("td"):
        if not td.has_attr("data-label"):
            problems.append(f"{filename}: td without data-label: {_text(td)[:60]!r}")
            break
    for handle in soup.select(".player-handle"):
        if _text(handle).lower().lstrip("@") in ("", "nil"):
            problems.append(f"{filename}: anonymous handle rendered: {_text(handle)!r}")
    return problems


NEW_TAB = "(opens in new tab)"


def _mythic_problems(r: Rendered, scope, build: CommonBuild, where: str,
                     share_visible: bool = False) -> List[str]:
    """The best player's mythic is listed (tagged) iff mythic_share is not None.

    The share ("worn by N of M") is shown iff its total is not None: a title
    plus sr-only text, or visible text on the build page (share_visible).
    Aggregated builds, player lists that cannot be counted and one-player
    builds have none. A total is never 1 (the one-player rule), so the share
    always reads "players".
    """
    problems = []
    share = r.f("mythic_share")(build)
    items = scope.select("li.set-mythic-item")
    if share is None:
        if items or scope.select(".tag-mythic"):
            problems.append(f"{where}: mythic shown but mythic_share is None")
        return problems
    if len(items) != 1:
        return [f"{where}: expected 1 li.set-mythic-item for {share['name']!r}, found {len(items)}"]
    item = items[0]
    link = item.select_one("a.set-mythic")
    if _text(link, visible=True) != share["name"]:
        problems.append(f"{where}: mythic {_text(link, visible=True)!r} != {share['name']!r}")
    if NEW_TAB not in _text(link):
        problems.append(f"{where}: mythic link has no new-tab note")
    if _text(item.select_one("span.tag-mythic")) != "Mythic":
        problems.append(f"{where}: mythic has no visible 'Mythic' tag")
    # The tag sits on the line of the name's last word: no break opportunity
    # between them, yet the words stay apart in text (&nbsp;).
    tag_prev = item.select_one("span.tag-mythic").previous_sibling
    if not (isinstance(tag_prev, str) and tag_prev == "\xa0"):
        problems.append(f"{where}: Mythic tag not joined to the name by &nbsp; ({tag_prev!r})")
    title = (link.get("title") or "") if link is not None else ""
    shown = _text(item.select_one(".mythic-share"))
    hidden = _text(item.select_one(":scope > .sr-only"))
    if share["total"] is not None:
        expected = f"Worn by {share['worn_by']} of {share['total']} players"
        if title != expected:
            problems.append(f"{where}: mythic title {title!r} != {expected!r}")
        if share_visible:
            want = f"worn by {share['worn_by']} of {share['total']}"
            if shown != want or hidden:
                problems.append(f"{where}: visible share {shown!r} (sr-only {hidden!r}) != {want!r}")
        else:
            want = f"(worn by {share['worn_by']} of {share['total']} players)"
            if hidden != want or shown:
                problems.append(f"{where}: sr-only share {hidden!r} (visible {shown!r}) != {want!r}")
    elif title or shown or hidden:
        problems.append(f"{where}: share shown without counts: {title!r} {shown!r} {hidden!r}")
    return problems


def _signature_set_problems(scope, build: CommonBuild, where: str) -> List[str]:
    links = [li.find("a") for li in scope.select("ul.set-list > li")
             if not {"set-mythic-item", "set-2pc-item"} & set(li.get("class") or []) and li.find("a")]
    names = [_text(a, visible=True) for a in links]
    expected = build.get_sorted_sets()
    problems = []
    if names != expected:
        problems.append(f"{where}: signature sets {names} != {expected}")
    if any(NEW_TAB not in _text(a) for a in links):
        problems.append(f"{where}: set link without a new-tab note")
    return problems


def _spoken(tag) -> str:
    """The tag's text as a screen reader gets it: sr-only text kept, aria-hidden
    parts left out (whitespace collapsed, no separator added, as _text)."""
    if tag is None:
        return ""
    tag = copy.copy(tag)
    for hidden in tag.select('[aria-hidden="true"]'):
        hidden.decompose()
    return " ".join(tag.get_text().split())


def _words(text: str) -> str:
    """The words of a text, for WCAG 2.5.3 (label in name): case, punctuation
    and symbols ("›", "-", "'", "/") ignored, whitespace collapsed."""
    return " ".join(re.sub(r"[^\w\s]", "", text).lower().split())


def _raw_parts(tag) -> List[tuple]:
    """The tag's direct children as (part, text), text exactly as written: part
    is "text" for a text node, else the element's class, "aria-hidden" for an
    aria-hidden element without a class, or the tag name. Unlike _text, it tells
    a no-break space from a breaking one, and a space inside a span from one
    beside it."""
    parts = []
    for node in tag.children:
        if isinstance(node, str):
            parts.append(("text", str(node)))
        elif node.get("class"):
            parts.append((" ".join(node["class"]), node.get_text()))
        else:
            parts.append(("aria-hidden" if node.get("aria-hidden") == "true" else node.name, node.get_text()))
    return parts


def _two_piece_problems(r: Rendered, scope, build: CommonBuild, where: str) -> List[str]:
    """The model player's complete 2-piece sets (two_piece_share): one
    li.set-2pc-item each, in the filter's order, after every other set. Each has
    the set's ESO-Hub link with its new-tab note (the line's only link), &nbsp;,
    the kind tag and no piece count. When the filter has counts, a visible
    "worn by N of M" follows, then "· K wear <set>" when it names a leader: the
    "·" is aria-hidden and a screen reader gets "; K wear <set>", and "K wear
    <set>" is one span.set-share-note, which moves to the next line whole. The
    share's spaces are checked as written (no-break or breaking, inside or
    beside a span), which _text cannot see. Without counts (one player, a list
    that cannot be counted) there is no share in any form.
    """
    expected = r.f("two_piece_share")(build)
    items = scope.select("li.set-2pc-item")
    if len(items) != len(expected):
        return [f"{where}: {len(items)} li.set-2pc-item for the 2-piece sets {[e['name'] for e in expected]}"]
    problems = []
    is_line = ["set-2pc-item" in (li.get("class") or []) for li in scope.select("ul.set-list > li")]
    if is_line != sorted(is_line):
        problems.append(f"{where}: a set is listed after the 2-piece lines")
    for li, want in zip(items, expected):
        name, kind = want["name"], want["kind"]
        links = li.find_all("a")
        if [_text(a, visible=True) for a in links] != [name]:
            problems.append(f"{where}: 2-piece line links {[_text(a, visible=True) for a in links]} != [{name!r}]")
            continue
        if NEW_TAB not in _text(links[0]):
            problems.append(f"{where}: {name} link has no new-tab note")
        if links[0].get("href") != r.f("eso_hub_set_url")(name):
            problems.append(f"{where}: {name} links to {links[0].get('href')!r}")
        tag = li.select_one("span.tag-2pc")
        if tag is None or _text(tag) != kind:
            problems.append(f"{where}: {name} tag {_text(tag)!r} != {kind!r}")
        elif not (isinstance(tag.previous_sibling, str) and tag.previous_sibling == "\xa0"):
            problems.append(f"{where}: {name} tag not joined to the name by &nbsp; ({tag.previous_sibling!r})")
        if li.select(".pieces, .tag-mythic, .mythic-share, [title]"):
            problems.append(f"{where}: {name} line has a piece count, mythic markup or a title")
        share, spoken_share, hidden = "", "", []
        if want["total"] is not None:
            share = spoken_share = f" worn by {want['worn_by']} of {want['total']}"
            if want["leader_name"] is not None:
                share += f" · {want['leader_worn_by']} wear {want['leader_name']}"
                spoken_share += f"; {want['leader_worn_by']} wear {want['leader_name']}"
                hidden = ["·"]
        elif li.select(".set-share") or "worn" in _text(li).lower():
            problems.append(f"{where}: {name} shows a share without counts: {_text(li)!r}")
        if _text(li, visible=True) != f"{name} {kind}{share}":
            problems.append(f"{where}: 2-piece line {_text(li, visible=True)!r} != {name + ' ' + kind + share!r}")
        if _spoken(li) != f"{name} {NEW_TAB} {kind}{spoken_share}":
            problems.append(f"{where}: 2-piece line reads {_spoken(li)!r} to a screen reader")
        aria_hidden = [_text(h) for h in li.select('[aria-hidden="true"]')]
        if aria_hidden != hidden:
            problems.append(f"{where}: {name} aria-hidden parts {aria_hidden} != {hidden}")
        shares = li.select("span.set-share")
        if share and len(shares) != 1:
            problems.append(f"{where}: {name} share is not one span.set-share")
        elif share:
            # Spaces as written: no-break spaces join "worn by", "N of M" and the
            # "·" (no line starts with it). The sr-only ";" ends in one, since
            # Chromium's text runs drop the breaking space after it ("22;13 wear").
            # That breaking space sits beside the note: inside, it would start the
            # note's line and vanish ("·13 wear"). The note is "K&nbsp;wear <set>".
            want_parts = [("text", f"worn\xa0by {want['worn_by']}\xa0of\xa0{want['total']}")]
            if hidden:
                want_parts += [("aria-hidden", "\xa0·"), ("sr-only", ";\xa0"), ("text", " "),
                               ("set-share-note", f"{want['leader_worn_by']}\xa0wear {want['leader_name']}")]
            if _raw_parts(shares[0]) != want_parts:
                problems.append(f"{where}: {name} share parts {_raw_parts(shares[0])} != {want_parts}")
        # "K wear <set>" is one span.set-share-note, an inline-block: it moves to
        # the next line whole, since a rival's name at the start of a line reads
        # as one more set, and wraps inside itself only when wider than the line.
        notes = [_text(note) for note in li.select("span.set-share > span.set-share-note")]
        want_notes = [f"{want['leader_worn_by']} wear {want['leader_name']}"] if hidden else []
        if notes != want_notes or len(li.select(".set-share-note")) != len(want_notes):
            problems.append(f"{where}: {name} note spans {notes} != {want_notes}")
    return problems


# --- trial pages -----------------------------------------------------------


def _row_problems(r: Rendered, row, build: CommonBuild, where: str) -> List[str]:
    problems = []
    best = build.best_player
    logs = row.select("a.trial-esologs-link")
    if len(logs) > 1:
        problems.append(f"{where}: {len(logs)} a.trial-esologs-link")
    elif best and best.player_url:
        if len(logs) != 1 or logs[0].get("href") != best.player_url:
            problems.append(f"{where}: ESO Logs link != best_player.player_url")
        elif not best.player_url.startswith(ESOLOGS):
            problems.append(f"{where}: ESO Logs link {best.player_url!r}")
    elif logs:
        problems.append(f"{where}: ESO Logs link shown without a player_url")

    # Build cell: a screen reader gets the name, with "(assumed)" after padded
    # lines. On trial pages the visible name is a mouse-only duplicate of the
    # Build link (hidden from assistive tech, out of the tab order) beside an
    # sr-only copy. On Top Builds (is_aggregated) it is plain text: as a link it
    # would open the build's page for one trial and boss without saying so
    # (bead 1mp).
    cell = row.select_one('td[data-label="Build"]')
    name = _text(cell, visible=True)
    if name != build.get_display_name(abbreviated=True):
        problems.append(f"{where}: build name {name!r} != {build.get_display_name(abbreviated=True)!r}")
    parts = build.get_display_parts(abbreviated=True)
    spoken = " / ".join(n + (" (assumed)" if padded else "") for n, _base, padded in parts)
    if _spoken(cell) != spoken:
        problems.append(f"{where}: build name reads {_spoken(cell)!r} to a screen reader, not {spoken!r}")
    copies = cell.select(":scope > span.sr-only") if cell is not None else []
    name_links = cell.select("a") if cell is not None else []
    if build.is_aggregated:
        if name_links or copies:
            problems.append(f"{where}: Top Builds build name is not plain text "
                            f"({len(name_links)} links, {len(copies)} sr-only copies)")
    else:
        if [_text(c) for c in copies] != [spoken]:
            problems.append(f"{where}: sr-only build name {[_text(c) for c in copies]} != [{spoken!r}]")
        name_link = cell.select_one("a.build-name") if cell is not None else None
        if (len(name_links) != 1 or name_link is None or name_link.get("aria-hidden") != "true"
                or name_link.get("tabindex") != "-1"):
            problems.append(f"{where}: build-name link is not a hidden, untabbable duplicate")

    # Build link: "Build", labelled with the build's name and sets. A Top Builds
    # row opens the build's page for one trial and boss, where its top player
    # was found, so its link names them: two muted lines inside the link,
    # "<trial>&nbsp;›" (the no-break space keeps "›" with the trial) and
    # "<boss>", and a label that starts with those words, "Build, <trial>,
    # <boss>: …" (bead 1mp). test_top_builds_page checks them against the page
    # the link opens. Trial page rows read "Build" alone, as before. Every label
    # contains the link's visible words in order (WCAG 2.5.3, label in name).
    sets = build.get_sorted_sets()
    named = build.get_display_name(abbreviated=True) + (f", {' + '.join(sets)}" if sets else "")
    if build.is_aggregated:
        want = f"Build, {build.trial_name}, {build.boss_name}: {named}"
        want_parts = [("text", "Build "), ("cell-sub", f"{build.trial_name}\xa0›"), ("text", " "),
                      ("cell-sub", build.boss_name)]
    else:
        want = f"View build page: {named}"
        want_parts = [("text", "Build")]
    link = row.select_one("a.trial-build-link")
    label = link.get("aria-label")
    if label != want:
        problems.append(f"{where}: Build link label {label!r} != {want!r}")
    if f" {_words(_text(link, visible=True))} " not in f" {_words(label or '')} ":
        problems.append(f"{where}: Build link label {label!r} does not contain its visible text "
                        f"{_text(link, visible=True)!r} (WCAG 2.5.3)")
    if _raw_parts(link) != want_parts:
        problems.append(f"{where}: Build link reads {_raw_parts(link)}, not {want_parts}")

    sets_cell = row.select_one('td[data-label="Signature sets"]')
    if sets_cell is None:
        return problems + [f"{where}: no Signature sets cell"]
    problems += _signature_set_problems(sets_cell, build, where)
    problems += _mythic_problems(r, sets_cell, build, where)

    top = row.select_one('td[data-label="Top player"]')
    if best is not None and top is not None:
        handle = best.display_handle()
        shown = _text(top.select_one(".player-handle"))
        if shown != handle:
            problems.append(f"{where}: top player handle {shown!r} != {handle!r}")
    return problems


def _trial_page_problems(r: Rendered, filename: str, sections: Dict[str, List[CommonBuild]]) -> List[str]:
    path = r.out / filename
    if not path.is_file():
        return [f"{filename}: not written"]
    soup = r.soup(filename)
    problems = _page_problems(soup, filename)
    if len(soup.find_all("h1")) != 1:
        problems.append(f"{filename}: {len(soup.find_all('h1'))} h1 elements")
    if not soup.find_all("h2"):
        problems.append(f"{filename}: no h2")
    ids = {tag["id"] for tag in soup.find_all(id=True)}
    for link in soup.select('nav[aria-label="Encounters"] a[href^="#"]'):
        if link["href"][1:] not in ids:
            problems.append(f"{filename}: encounter link {link['href']!r} has no target")

    anchor, href_of = r.f("boss_anchor"), r.f("build_href")
    for section_name, builds in sections.items():
        section = soup.find(id=anchor(section_name))
        if section is None:
            problems.append(f"{filename}: no section id={anchor(section_name)!r}")
            continue
        if _text(section.find("h2")) != section_name:
            problems.append(f"{filename}: section h2 {_text(section.find('h2'))!r} != {section_name!r}")
        rows = section.select("table tbody tr")
        if len(rows) != len(builds):
            problems.append(f"{filename} / {section_name}: {len(rows)} rows for {len(builds)} builds")
        # One accessible name per target: builds that differ only by sets need
        # different Build link labels.
        hrefs_by_label = collections.defaultdict(set)
        for link in section.select("a.trial-build-link"):
            hrefs_by_label[link.get("aria-label")].add(link.get("href"))
        for label, hrefs in hrefs_by_label.items():
            if len(hrefs) > 1:
                problems.append(f"{filename} / {section_name}: {label!r} names {len(hrefs)} pages")
        for i, row in enumerate(rows, 1):
            where = f"{filename} / {section_name} row {i}"
            links = row.select("a.trial-build-link")
            if len(links) != 1:
                problems.append(f"{where}: {len(links)} a.trial-build-link")
                continue
            href = links[0].get("href") or ""
            if not (r.out / href).is_file():
                problems.append(f"{where}: build link target missing: {href!r}")
            # Two builds can share a filename (u50): accept either.
            candidates = [b for b in builds if href_of(b) == href]
            if not candidates:
                problems.append(f"{where}: {href!r} is not a build of this section")
                continue
            results = [_row_problems(r, row, b, where) for b in candidates]
            if all(results):
                problems += results[0]
    return problems


def _sections_by_trial(builds: List[CommonBuild]) -> Dict[str, Dict[str, List[CommonBuild]]]:
    grouped: Dict[str, Dict[str, List[CommonBuild]]] = collections.defaultdict(dict)
    for build in builds:
        grouped[build.trial_name].setdefault(build.boss_name, []).append(build)
    return grouped


# --- build pages -----------------------------------------------------------


def _missing_text(missing: int) -> str:
    return {1: "One line not detected", 2: "Two lines not detected"}.get(missing, "No class lines detected")


def _class_problems(box, build: CommonBuild, where: str) -> List[str]:
    """The Class fact follows get_class_summary (spec D3)."""
    summary = build.get_class_summary()
    problems = []
    value = _text(box.find("div", class_="value"))
    if value != summary["base_class"]:
        problems.append(f"{where}: Class value {value!r} != {summary['base_class']!r}")
    details = [_text(d) for d in box.find_all("div", class_="detail")]
    text = " | ".join(details)
    state = summary["state"]
    # Wrapping: on the assumed line every comma sits right after its name, with no
    # space in between that a wrap could take, so no line starts with ",".
    for d in box.find_all("div", class_="detail-assumed"):
        for name in d.find_all(class_="subclass-padded")[:-1]:
            after = name.next_sibling
            if not (isinstance(after, str) and after.startswith(",")):
                problems.append(f"{where}: assumed name {_text(name)!r} is followed by {after!r}, not its comma")
    assumed = f"Assumed: {', '.join(summary['assumed'])}"
    if state == "pure":
        if "Pure class" not in details or "assumed" in text.lower():
            problems.append(f"{where}: pure build shows {details}")
    elif state == "pure_assumed":
        if details[:2] != ["Pure class", assumed]:
            problems.append(f"{where}: pure_assumed build shows {details}, want ['Pure class', {assumed!r}]")
    elif state == "none_slotted":
        if "No class skills slotted" not in details or "Pure" in text:
            problems.append(f"{where}: none_slotted build shows {details}")
    elif state == "subclassed":
        borrowed = " ".join(f"+{line}" for line in summary["borrowed"])
        if "Pure" in text or not details or details[0] != borrowed:
            problems.append(f"{where}: subclassed build shows {details}, want {borrowed!r} first")
        if summary["assumed"] and assumed not in details:
            problems.append(f"{where}: subclassed build shows {details}, assumed {summary['assumed']}")
        if summary["missing"] and _missing_text(summary["missing"]) not in details:
            problems.append(f"{where}: subclassed build shows {details}, {summary['missing']} missing")
    elif state == "partial":
        if _missing_text(summary["missing"]) not in details or "Pure" in text:
            problems.append(f"{where}: partial build shows {details}, {summary['missing']} missing")
    elif state == "unknown_class":
        if "Pure" in text or (summary["lines"] and " / ".join(summary["lines"]) not in details):
            problems.append(f"{where}: unknown-class build shows {details}")

    masteries = list(build.best_player.class_masteries or [])
    shown = [d for d in details if d.startswith("Masteries")]
    expected = [f"Masteries: {', '.join(masteries)}"] if masteries else []
    if shown != expected:
        problems.append(f"{where}: masteries line {shown} != {expected}")
    return problems


def _build_page_problems(r: Rendered, filename: str, build: CommonBuild, aggregated: bool = False) -> List[str]:
    soup = r.soup(filename)
    bp = build.best_player
    problems = _page_problems(soup, filename)
    where = filename

    h1s = soup.find_all("h1")
    if len(h1s) != 1 or _text(h1s[0], visible=True) != build.get_display_name():
        problems.append(f"{where}: h1 {[_text(h, visible=True) for h in h1s]} != [{build.get_display_name()!r}]")

    # Breadcrumb: Home / trial / boss (linked to its section) / build.
    crumbs = soup.select('nav[aria-label="Breadcrumb"] li')
    if not crumbs or crumbs[-1].select_one('[aria-current="page"]') is None:
        problems.append(f"{where}: breadcrumb without aria-current page")
    hrefs = [a.get("href") for a in soup.select('nav[aria-label="Breadcrumb"] a')]
    if aggregated:
        expected_hrefs = ["index.html", "tldr-top-builds.html"]
    else:
        trial_file = _trial_file(build.trial_name)
        expected_hrefs = ["index.html", trial_file, f"{trial_file}#{r.f('boss_anchor')(build.boss_name)}"]
    if hrefs != expected_hrefs:
        problems.append(f"{where}: breadcrumb {hrefs} != {expected_hrefs}")
    for href in hrefs:
        page, _, fragment = (href or "").partition("#")
        if not (r.out / page).is_file():
            problems.append(f"{where}: breadcrumb target {page!r} missing")
        elif fragment and r.soup(page).find(id=fragment) is None:
            problems.append(f"{where}: breadcrumb fragment #{fragment} not in {page}")

    meta = _text(soup.select_one("section.build-head p.page-meta"))
    trials = getattr(build, "trials_appeared_in", None) or []
    where_shown = ", ".join(trials) if aggregated and trials else f"{build.trial_name} › {build.boss_name}"
    if f" · {where_shown} · " not in meta:
        problems.append(f"{where}: meta line {meta!r} does not name {where_shown!r}")
    # The number of players the meta line states is the number of different
    # players (repeat entries are stated as entries, not as more players). Only
    # checkable when every entry is stored (true for real data and the fixture;
    # a shorter list is covered by test_top_builds_skip_incomplete_player_lists
    # and the mythic share tests).
    if build.all_players and build.count == len(build.all_players):
        players = len({_player_key(p) for p in build.all_players})
        stated = re.search(r" · (?:(\d+) entries from )?(\d+) players? in \d+ reports?$", meta)
        if stated is None:
            problems.append(f"{where}: meta line {meta!r} has no player count")
        else:
            entries, said = stated.group(1), int(stated.group(2))
            if said != players:
                problems.append(f"{where}: meta line says {said} players, the build has {players}")
            if entries is not None and int(entries) != len(build.all_players):
                problems.append(f"{where}: meta line says {entries} entries, the build has {len(build.all_players)}")

    # ESO Logs control in the header card: the best player's own fight.
    logs = [a for a in soup.select("section.build-head a[href]") if a["href"].startswith(ESOLOGS)]
    expected_logs = [bp.player_url] if bp.player_url else []
    if [a["href"] for a in logs] != expected_logs:
        problems.append(f"{where}: ESO Logs control {[a['href'] for a in logs]} != {expected_logs}")

    # Facts row.
    boxes = {}
    for box in soup.select("div.info-box"):
        label = box.find("div", class_="label")
        if label is not None:
            boxes[_text(label)] = box
    if any("Trial" in label for label in boxes):
        problems.append(f"{where}: fact labels {sorted(boxes)}")
    mundus_box = next((box for label, box in boxes.items() if "Mundus" in label), None)
    if mundus_box is None or mundus_box.find("div", class_="value") is None:
        problems.append(f"{where}: no div.info-box > div.label 'Mundus' + div.value")
    else:
        shown = _text(mundus_box.find("div", class_="value"), visible=True)
        if shown != (bp.mundus or "Unknown"):
            problems.append(f"{where}: Mundus {shown!r} != {bp.mundus or 'Unknown'!r}")
    model = boxes.get("Model player")
    if model is None:
        problems.append(f"{where}: no Model player fact")
    else:
        if _text(model.select_one(".player-handle")) != bp.display_handle():
            problems.append(f"{where}: model handle {_text(model.select_one('.player-handle'))!r}")
        if bp.get_primary_metric_name() not in _text(model):
            problems.append(f"{where}: model metric missing")
    if "Class" not in boxes:
        problems.append(f"{where}: no Class fact")
    else:
        problems += _class_problems(boxes["Class"], build, where)
    if "Sets" not in boxes:
        problems.append(f"{where}: no Sets fact")
    else:
        problems += _signature_set_problems(boxes["Sets"], build, f"{where} Sets")
        problems += _mythic_problems(r, boxes["Sets"], build, f"{where} Sets", share_visible=True)
        problems += _two_piece_problems(r, boxes["Sets"], build, f"{where} Sets")

    # Abilities: one tile per slotted ability, an img for each icon, icons on disk.
    bars = [("Front bar", bp.abilities_bar1 or []), ("Back bar", bp.abilities_bar2 or [])]
    abilities = [a for _, bar in bars for a in bar]
    tiles = soup.select("div.abilities-bar > div.ability")
    imgs = soup.select("div.abilities-bar > div.ability > img")
    if len(tiles) != len(abilities):
        problems.append(f"{where}: {len(tiles)} ability tiles for {len(abilities)} abilities")
    if len(imgs) != sum(1 for a in abilities if a.ability_icon):
        problems.append(f"{where}: {len(imgs)} ability icons")
    for img in imgs:
        if not (r.out / img["src"]).is_file():
            problems.append(f"{where}: icon {img['src']!r} missing")
    shown_bars = [_text(h) for h in soup.select("section.build-section h3")]
    if shown_bars != [title for title, bar in bars if bar]:
        problems.append(f"{where}: bar headings {shown_bars}")

    # Gear: readable slot names, the mythic row tagged, an item name for every row.
    # Empty slots (no set, item or trait, e.g. the off hand under a two-hander) are hidden.
    gear = [g for g in (bp.gear or [])
            if g.slot in GEAR_SLOT_LABELS and (g.set_name or g.item_name or g.trait)]
    rows = soup.select("table.gear-table tbody tr")
    slots = [_text(row.select_one('td[data-label="Slot"]')) for row in rows]
    if slots != [GEAR_SLOT_LABELS[g.slot] for g in gear]:
        problems.append(f"{where}: gear slots {slots}")
    mythic = r.f("mythic_set")(bp)
    tagged = sum(1 for row in rows if row.select_one('td[data-label="Set"] .tag-mythic'))
    expected_tagged = sum(1 for g in gear if mythic and g.set_name == mythic)
    if tagged != expected_tagged:
        problems.append(f"{where}: {tagged} gear rows tagged Mythic, expected {expected_tagged}")
    for piece, row in zip(gear, rows):
        item = _text(row.select_one('td[data-label="Item"]'))
        if not item or (not piece.item_name and piece.set_name and not item.startswith(piece.set_name)):
            problems.append(f"{where}: gear {piece.slot} item {item!r}")

    # Other players: one row per player (anonymous players keyed by character).
    model_key = _player_key(bp)
    others = {_player_key(p) for p in build.all_players if _player_key(p) != model_key}
    heading = [_text(h) for h in soup.find_all("h2") if _text(h).startswith("Other players")]
    expected_heading = [f"Other players ({len(others)})"] if others else []
    if heading != expected_heading:
        problems.append(f"{where}: {heading} != {expected_heading}")
    player_rows = soup.select("table.players-table tbody tr")
    if len(player_rows) != len(others):
        problems.append(f"{where}: {len(player_rows)} other-player rows for {len(others)} players")
    return problems


def _sample(r: Rendered, k: int = BUILD_SAMPLE) -> List[str]:
    """All pages when few; else the first page (by name) of each feature combination plus k evenly spaced."""
    names = sorted(r.build_pages)
    if len(names) <= 2 * k:
        return names
    picked = {}
    for name in names:
        build = r.build_pages[name]
        bp = build.best_player
        key = (build.get_class_summary()["state"], r.f("mythic_share")(build) is not None,
               not bp.display_handle(), (bp.role or "").lower(), bool(bp.class_masteries),
               bool(bp.abilities_bar2), bool(bp.mundus))
        picked.setdefault(key, name)
    step = len(names) / k
    picked.update({("even", i): names[int(i * step)] for i in range(k)})
    return sorted(set(picked.values()))


# --- tests: every dataset --------------------------------------------------


def test_render_logs_no_errors(rendered):
    errors = [f"{rec.name}: {rec.getMessage()}" for rec in rendered.log_records if rec.levelno >= logging.ERROR]
    assert not errors, _report(errors)


def test_templates_print_no_undefined_values(rendered):
    assert not rendered.undefined, _report(sorted(collections.Counter(rendered.undefined)))


def test_every_build_page_is_written(rendered):
    href_of = rendered.f("build_href")
    missing = [href_of(b) for b in rendered.builds if not (rendered.out / href_of(b)).is_file()]
    missing += [name for name in rendered.tldr_pages if not (rendered.out / name).is_file()]
    assert not missing, _report(missing)
    assert all(href_of(b) == PageGenerator.build_page_filename(b) for b in rendered.builds)
    trial_files = {_trial_file(b.trial_name) for b in rendered.builds}
    on_disk = {p.name for p in rendered.out.glob("*.html")} - NON_BUILD_PAGES - trial_files
    assert on_disk == set(rendered.build_pages) | set(rendered.tldr_pages)


def test_trial_pages(rendered):
    problems = []
    for trial_name, sections in _sections_by_trial(rendered.builds).items():
        problems += _trial_page_problems(rendered, _trial_file(trial_name), sections)
    assert not problems, _report(problems)


# The Top Builds sections in page order, each with the role whose aggregated
# builds it lists (generate_tldr_summary_page: trash last, at most 10 rows).
TOP_BUILDS_SECTIONS = {"Top DPS Builds": "dps", "Top Healer Builds": "healer",
                       "Top Tank Builds": "tank", "Top Trash Builds": "trash"}


def _opened_page_problems(r: Rendered, row, href: str, build: CommonBuild, where: str) -> List[str]:
    """The page a Top Builds row's links open, read back from disk. It is the
    build's page for one trial and boss: its breadcrumb names the trial and
    boss that the row's Build link names, visibly and in its label. Its model
    player is the row's Top player, in the fight the row's ESO Logs link opens."""
    page = r.soup(href)
    crumbs = [_text(a) for a in page.select('nav[aria-label="Breadcrumb"] a')]
    if len(crumbs) != 3 or crumbs[0] != "Home":
        return [f"{where}: {href} is not the build page of one trial and boss (breadcrumb {crumbs})"]
    trial, boss = crumbs[1], crumbs[2]
    problems = []
    link = row.select_one("a.trial-build-link")
    shown = [_text(line) for line in link.select(":scope > span.cell-sub")]
    if shown != [f"{trial} ›", boss]:
        problems.append(f"{where}: Build link names {shown}; {href} is {trial} › {boss}")
    if not (link.get("aria-label") or "").startswith(f"Build, {trial}, {boss}: "):
        problems.append(f"{where}: Build link label {link.get('aria-label')!r} does not name {trial}, {boss}")

    def who(scope, metric):
        return [_text(scope.select_one(s)) for s in (".player-handle", ".player-char", metric)] if scope else None

    model = next((box for box in page.select("div.info-box")
                  if _text(box.find("div", class_="label")) == "Model player"), None)
    top = row.select_one('td[data-label="Top player"]')
    if who(model, "div.detail.num") != who(top, "span.cell-sub.num"):
        problems.append(f"{where}: {href} has model player {who(model, 'div.detail.num')}, "
                        f"the row's Top player is {who(top, 'span.cell-sub.num')}")
    fight = [a["href"] for a in page.select("section.build-head a[href]") if a["href"].startswith(ESOLOGS)]
    if fight != [a.get("href") for a in row.select("a.trial-esologs-link")]:
        problems.append(f"{where}: {href} opens ESO Logs at {fight}, the row elsewhere")
    # The page on disk is that of the boss build the row's top player came from
    # (another build with the same file name, written later, would replace it:
    # bead 58f).
    on_disk = r.build_pages.get(href)
    if on_disk is None or on_disk.best_player is not build.best_player:
        problems.append(f"{where}: {href} on disk is not the page of the build the row's top player came from")
    return problems


def test_top_builds_page(rendered):
    """A Top Builds row counts its build over every trial and boss, but its links
    open the build's page for one trial and boss: the one where its top player
    was found (aggregate_builds_across_trials copies that build's trial and
    boss, and build_href makes the file name from them). Each row keeps that
    href, the page exists, the Build link names its trial and boss, and its
    model player is the row's Top player (bead 1mp). Rows are matched to their
    aggregated build by section and place, not by href."""
    r = rendered
    filename = "tldr-top-builds.html"
    soup = r.soup(filename)
    problems = _page_problems(soup, filename)
    if len(soup.find_all("h1")) != 1:
        problems.append(f"{filename}: {len(soup.find_all('h1'))} h1 elements")
    sections = {name: r.aggregated[role][:10] if role == "trash" else r.aggregated[role]
                for name, role in TOP_BUILDS_SECTIONS.items() if r.aggregated.get(role)}
    shown = [_text(h2) for h2 in soup.select("section.encounter-section > h2")]
    if shown != list(sections):
        problems.append(f"{filename}: sections {shown} != {list(sections)}")
    if sections and not soup.select("table tbody tr"):
        problems.append(f"{filename}: no rows")
    for section_name, builds in sections.items():
        section = soup.find(id=r.f("boss_anchor")(section_name))
        rows = section.select("table tbody tr") if section is not None else []
        if len(rows) != len(builds):
            problems.append(f"{filename} / {section_name}: {len(rows)} rows for {len(builds)} builds")
        for i, (row, build) in enumerate(zip(rows, builds), 1):
            where = f"{filename} / {section_name} row {i}"
            if not build.is_aggregated:
                problems.append(f"{where}: {build.build_slug} is not an aggregated build")
                continue
            links = row.select("a.trial-build-link")
            if len(links) != 1:
                problems.append(f"{where}: {len(links)} a.trial-build-link")
                continue
            href = links[0].get("href") or ""
            want = PageGenerator.build_page_filename(build)
            if href != want or r.f("build_href")(build) != want:
                problems.append(f"{where}: Build link {href!r} != {want!r}")
                continue
            if not (r.out / href).is_file():
                problems.append(f"{where}: build link target missing: {href!r}")
                continue
            problems += _row_problems(r, row, build, where)
            problems += _opened_page_problems(r, row, href, build, where)
    assert not problems, _report(problems)


# The links of the fixture's Top Builds rows, word for word: href (the page it
# opens, unchanged), visible text (sr-only text left out) and label, which
# starts with the visible words. An apostrophe trial and a '/' boss.
FIXTURE_TOP_BUILDS_LINKS = [
    ("kynes-aegis-lord-falgravn-ass-shadow-siphon-perfected-slivers-of-the-null-arca-savage-werewolf.html",
     "Build Kyne's Aegis › Lord Falgravn",
     "Build, Kyne's Aegis, Lord Falgravn: Assassination / Shadow / Siphoning, "
     "Perfected Slivers of the Null Arca + Savage Werewolf"),
    ("lucent-citadel-zilyesset---count-ryelaz-ardent-draconic-earthen-roar-of-alkosh-zens-redress.html",
     "Build Lucent Citadel › Zilyesset / Count Ryelaz",
     "Build, Lucent Citadel, Zilyesset / Count Ryelaz: Ardent / Draconic / Earthen, "
     "Roar of Alkosh + Z'en's Redress"),
]


def test_fixture_top_builds_links(fixture_render):
    soup = fixture_render.soup("tldr-top-builds.html")
    shown = [(a.get("href"), _text(a, visible=True), a.get("aria-label")) for a in soup.select("a.trial-build-link")]
    assert shown == FIXTURE_TOP_BUILDS_LINKS


def test_top_builds_link_label_escapes_names(fixture_render, tmp_path):
    """Trial and boss names reach the Top Builds Build link from builds.json
    (boss names from ESO Logs). Escaped once, a name with ", <, & or ' reads
    back exactly, in the label and on the two lines, and adds no markup."""
    build = copy.copy(fixture_render.aggregated["dps"][0])
    build.trial_name, build.boss_name = f"Trial {HOSTILE}", f"Boss {HOSTILE}"
    page = Path(_gen(tmp_path / "u51", write_cards=False).generate_tldr_summary_page({"dps": [build]}))
    links = BeautifulSoup(page.read_text(encoding="utf-8"), "html.parser").select("a.trial-build-link")
    assert len(links) == 1
    sets = " + ".join(build.get_sorted_sets())
    assert links[0].get("aria-label") == \
        f"Build, Trial {HOSTILE}, Boss {HOSTILE}: {build.get_display_name(abbreviated=True)}, {sets}"
    assert _raw_parts(links[0]) == [("text", "Build "), ("cell-sub", f"Trial {HOSTILE}\xa0›"), ("text", " "),
                                    ("cell-sub", f"Boss {HOSTILE}")]
    assert [tag.name for tag in links[0].find_all(True)] == ["span", "span"]


# Rules the Top Builds rows' Build link label needs (bead 1mp), written on that
# page only, and the Links column width.
TOP_BUILDS_ONLY_CSS = [
    re.compile(r"\.trial-table span\.build-name\s*\{\s*color:\s*var\(--text-heading\);\s*\}"),
    re.compile(r"\.trial-links \.cell-sub\s*\{\s*white-space:\s*normal;\s*\}"),
]
LINKS_COLUMN = re.compile(r"\.trial-table \.c-links\s*\{\s*width:\s*([^;{}]+);\s*\}")
# From 1024px the Top Builds Links column: 144px, 9rem at the default text
# size; with large text it grows only once 7rem is wider.
TOP_BUILDS_LINKS_WIDTH = "max(7rem, 144px)"
# A rule (selector, declarations; inside @media blocks too) that would hide the
# Build link's trial and boss lines, or the link, from sight.
CSS_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
LINKS_CELL_SELECTOR = re.compile(r"cell-sub|trial-build-link|trial-links|data-label=\"Links\"")
HIDING = re.compile(r"display:\s*none|visibility:\s*(?:hidden|collapse)|(?<![\w-])clip(?:-path)?\s*:"
                    r"|font-size:\s*0(?![.\d])|opacity:\s*0(?:\.0*)?\s*(?:;|!|$)")


def _links_column(css: str) -> Dict[str, List[str]]:
    """The Links column widths, by media query and in CSS order."""
    return {"all": LINKS_COLUMN.findall(css),
            **{q: [w for block in _media_blocks(css, q) for w in LINKS_COLUMN.findall(block)]
               for q in ("(min-width: 769px)", "(min-width: 1024px)")}}


def test_only_top_builds_gets_the_link_label_rules(rendered):
    """On Top Builds the build name is plain text in the heading colour, the
    Build link's trial and boss lines may wrap, and from 1024px the Links
    column is 144px (9rem at the default text size; 7rem below 1024px, as on
    every trial page), room for "Trial ›" and most boss names on a line each.
    With large text it grows only once 7rem is wider, so the other columns
    keep their room. No rule hides the lines, on any screen. Trial pages get
    none of these rules."""
    r = rendered
    css = _page_css(r.out / "tldr-top-builds.html")
    assert [len(rule.findall(css)) for rule in TOP_BUILDS_ONLY_CSS] == [1] * len(TOP_BUILDS_ONLY_CSS)
    assert _links_column(css) == {"all": ["7rem", TOP_BUILDS_LINKS_WIDTH], "(min-width: 769px)": ["7rem"],
                                  "(min-width: 1024px)": [TOP_BUILDS_LINKS_WIDTH]}
    hiding = [f"{' '.join(sel.split())} {{{' '.join(decls.split())}}}" for sel, decls in CSS_RULE.findall(css)
              if LINKS_CELL_SELECTOR.search(sel) and HIDING.search(decls)]
    assert not hiding, f"rules that hide the Build link's trial and boss lines: {hiding}"
    problems = []
    for trial in sorted({_trial_file(b.trial_name) for b in r.builds}):
        css = _page_css(r.out / trial)
        if any(rule.search(css) for rule in TOP_BUILDS_ONLY_CSS):
            problems.append(f"{trial}: has a Top Builds rule")
        if _links_column(css) != {"all": ["7rem"], "(min-width: 769px)": ["7rem"], "(min-width: 1024px)": []}:
            problems.append(f"{trial}: Links column {_links_column(css)}")
    assert not problems, _report(problems)


def test_build_pages(rendered):
    problems = []
    for name in _sample(rendered):
        problems += _build_page_problems(rendered, name, rendered.build_pages[name])
    assert not problems, _report(problems)


def test_aggregated_build_pages(rendered):
    problems = []
    for name, build in sorted(rendered.tldr_pages.items()):
        problems += _build_page_problems(rendered, name, build, aggregated=True)
    assert not problems, _report(problems)


def test_text_guards_on_every_page(rendered):
    problems = []
    for page in sorted(rendered.out.glob("*.html")):
        html = page.read_text(encoding="utf-8")
        for pattern, what in FORBIDDEN_TEXT:
            if pattern.search(html):
                problems.append(f"{page.name}: {what}")
        if any("data-label=" not in td for td in TD_RE.findall(html)):
            problems.append(f"{page.name}: td without data-label")
        for attrs, inner in NEW_TAB_LINK_RE.findall(html):
            if "(opens in new tab)" not in inner and "(opens in new tab)" not in attrs:
                problems.append(f"{page.name}: new-tab link without a note: {inner[:60]!r}")
                break
        for block in JSON_LD_RE.findall(html):
            try:
                json.loads(block)
            except ValueError as e:
                problems.append(f"{page.name}: JSON-LD does not parse: {e}")
    assert not problems, _report(problems)


def test_build_finder_lists_the_mythic(rendered):
    """Finder Signature Sets show the best player's mythic, as the trial table does."""
    r = rendered
    by_file: Dict[str, List[CommonBuild]] = {}
    for b in r.builds:
        by_file.setdefault(r.pg.build_page_filename(b), []).append(b)
    rows = r.soup("build-finder.html").select("#finder-table tbody tr:not(#finder-empty)")
    assert rows, "finder has no rows"
    problems, checked, with_mythic = [], 0, 0
    for row in rows:
        href = row.select_one("a.finder-build-link")["href"]
        candidates = by_file.get(href, [])
        if len(candidates) != 1:  # duplicate filenames (bead 58f): row cannot be matched
            continue
        build = candidates[0]
        cell = row.select_one('td[data-label="Signature Sets"]')
        problems += _mythic_problems(r, cell, build, f"build-finder.html {href}")
        checked += 1
        with_mythic += r.f("mythic_share")(build) is not None
    assert checked and with_mythic, (checked, with_mythic)
    assert not problems, _report(problems)


# Mythic shares the one-player rule leaves out: builds whose model wears a
# mythic and that only one player used, counted over every stored build, as
# final_rule.py counts them ("mythic shares suppressed"). A change to
# output/uNN/builds.json moves them. The test also reads each such build's
# own page. Two of them, tank builds in u50, share their page's filename
# with a DPS build (bead 58f) and are written after it, so the page on disk
# is theirs; if that order flips, the test names the page it lost.
ONE_PLAYER_MYTHIC_SHARES = {"fixture": 0, "u48": 59, "u49": 71, "u50": 73}


def _one_player(build: CommonBuild) -> bool:
    """A whole stored player list with one different player in it."""
    players = build.all_players or []
    return bool(players) and build.count == len(players) and len({_player_key(p) for p in players}) == 1


def test_one_player_builds_show_no_mythic_share(rendered):
    """The one-player rule: the mythic is listed with no "worn by 1 of 1", in
    the share and on the build's own page."""
    r = rendered
    share_of, href_of = r.f("mythic_share"), r.f("build_href")
    problems = []
    suppressed = 0
    for b in r.builds:
        share = share_of(b)
        if share is None or not _one_player(b):
            continue
        suppressed += 1
        filename = href_of(b)
        if share["worn_by"] is not None or share["total"] is not None:
            problems.append(f"{filename}: one-player build has a share {share}")
        if r.build_pages.get(filename) is not b:
            problems.append(f"{filename}: the page on disk is a later build's with the same filename (bead 58f)")
            continue
        sets = [box for box in r.soup(filename).select("div.info-box")
                if _text(box.find("div", class_="label")) == "Sets"]
        if len(sets) != 1:
            problems.append(f"{filename}: {len(sets)} Sets facts")
            continue
        problems += _mythic_problems(r, sets[0], b, f"{filename} Sets", share_visible=True)
    assert not problems, _report(problems)
    assert r.name in ONE_PLAYER_MYTHIC_SHARES, \
        f"no one-player share pin for {r.name} (docs/UPDATE_FLIP.md step 2); measured {suppressed}"
    assert suppressed == ONE_PLAYER_MYTHIC_SHARES[r.name]


# The model player's complete 2-piece sets on the build pages (bead c8e;
# docs/COMPLETE_2PC_SETS_PLAN.md §6.3). First counted through the two_piece_share
# filter over every stored build, as final_rule.py and leader_merge.py count
# them: builds with a line, lines, tags (Arena, Monster, 2-piece), leader notes,
# and shares the one-player rule leaves out. Then on the rendered trial build
# pages (not tldr-*): pages with an li.set-2pc-item, those items, their notes
# and the items without a share. Two u50 pages are shared by two builds (bead 58f)
# and show the one written last, a one-player tank build, so u50's pages lack two
# 2-player DPS builds' lines. A change
# to output/uNN/builds.json or a new game bundle moves the pins (§6.7). A newly
# frozen archive needs an entry here and in TWO_PIECE_EXACT_LINES ({} will do
# there); the failure prints the measured values.
TWO_PIECE_PINS = {
    "fixture": dict(builds=6, lines=7, tags=(6, 1, 0), notes=0, suppressed=0,
                    pages=6, items=7, page_notes=0, page_suppressed=0),
    "u48": dict(builds=453, lines=541, tags=(347, 194, 0), notes=39, suppressed=99,
                pages=453, items=541, page_notes=39, page_suppressed=99),
    "u49": dict(builds=463, lines=541, tags=(324, 217, 0), notes=35, suppressed=147,
                pages=463, items=541, page_notes=35, page_suppressed=147),
    "u50": dict(builds=505, lines=626, tags=(431, 195, 0), notes=22, suppressed=175,
                pages=503, items=624, page_notes=22, page_suppressed=175),
}
FACT_LABELS = ["Model player", "Class", "Mundus", "Sets"]
FACT_LABEL_RE = re.compile(r'<div class="info-box(?: [^"]*)?">\s*<div class="label">([^<]*)</div>')
SETS_FACT_RE = re.compile(r'<div class="info-box info-sets">.*?</div>\s*</div>', re.DOTALL)


def _facts(r: Rendered, filename: str):
    """A build page's fact labels, and its Sets fact parsed on its own (None if
    the page has not exactly one): cheaper than parsing, and keeping, every page
    of an archive."""
    html = (r.out / filename).read_text(encoding="utf-8")
    sets = SETS_FACT_RE.findall(html)
    return FACT_LABEL_RE.findall(html), (BeautifulSoup(sets[0], "html.parser") if len(sets) == 1 else None)


def test_two_piece_lines_on_every_build_page(rendered):
    """Every trial build page lists its build's complete 2-piece sets as
    _two_piece_problems describes, beside signature sets and a mythic that pass
    their own checks, in exactly the facts Model player, Class, Mundus and Sets;
    Top Builds build pages list none. The counts are pinned (TWO_PIECE_PINS)."""
    r = rendered
    lines_of, href_of = r.f("two_piece_share"), r.f("build_href")
    problems = []
    tags = collections.Counter()
    measured = dict.fromkeys(("builds", "lines", "notes", "suppressed", "pages", "items",
                              "page_notes", "page_suppressed"), 0)
    for b in r.builds:
        found = lines_of(b)
        measured["builds"] += bool(found)
        measured["lines"] += len(found)
        for item in found:
            tags[item["kind"]] += 1
            measured["notes"] += item["leader_name"] is not None
            if item["total"] is None:
                measured["suppressed"] += 1
                if not _one_player(b):  # every stored list is whole: only the one-player rule leaves counts out
                    problems.append(f"{href_of(b)}: {item['name']} has no counts, but more than one player")
    for filename, build in sorted(r.build_pages.items()):
        labels, fact = _facts(r, filename)
        if labels != FACT_LABELS or fact is None:
            problems.append(f"{filename}: facts {labels}, {'one' if fact else 'no single'} Sets fact")
            continue
        where = f"{filename} Sets"
        problems += _signature_set_problems(fact, build, where)
        problems += _mythic_problems(r, fact, build, where, share_visible=True)
        problems += _two_piece_problems(r, fact, build, where)
        items = fact.select("li.set-2pc-item")
        measured["pages"] += bool(items)
        measured["items"] += len(items)
        measured["page_notes"] += sum(1 for li in items if li.select_one('.set-share [aria-hidden="true"]'))
        measured["page_suppressed"] += sum(1 for li in items if li.select_one(".set-share") is None)
    for filename in sorted(r.tldr_pages):
        labels, fact = _facts(r, filename)
        if labels != FACT_LABELS or fact is None or fact.select("li.set-2pc-item, .tag-2pc, .set-share"):
            problems.append(f"{filename}: facts {labels}, or a 2-piece line on a Top Builds build page")
    assert not problems, _report(problems)
    measured["tags"] = (tags["Arena"], tags["Monster"], tags["2-piece"])
    assert set(tags) <= {"Arena", "Monster", "2-piece"}, tags
    assert r.name in TWO_PIECE_PINS, f"no 2-piece pins for {r.name} (docs/UPDATE_FLIP.md step 2); measured {measured}"
    assert measured == TWO_PIECE_PINS[r.name]


def test_two_piece_lines_only_on_per_boss_build_pages(rendered):
    """Only the build page Sets fact lists 2-piece sets (owner decision D3 a): no
    trial table, Top Builds page, Build Finder, home or About page has one."""
    r = rendered
    markup = re.compile(r'class="[^"]*\b(?:set-2pc-item|tag-2pc|set-share)\b')
    others = sorted(p.name for p in r.out.glob("*.html") if p.name not in r.build_pages)
    assert {"index.html", "about.html", "build-finder.html", "tldr-top-builds.html"} <= set(others)
    shown = [name for name in others if markup.search((r.out / name).read_text(encoding="utf-8"))]
    assert not shown, _report(shown)


def test_deployment_check_selectors_still_match(rendered):
    """C0, C2, C3 and C4 pass; an Unknown mundus (data) is only a warning in C3."""
    out = str(rendered.out)
    checker = DeploymentChecker(out)
    assert checker.check_0_home_page_loads(), checker.errors
    assert checker.check_2_trial_pages(), checker.errors
    assert not checker.warnings, checker.warnings

    checker = DeploymentChecker(out)
    assert checker.check_3_build_pages(), checker.errors
    assert all("Mundus is Unknown" in w for w in checker.warnings if "Mundus" in w), checker.warnings

    checker = DeploymentChecker(out)
    assert checker.check_4_build_finder(), checker.errors
    assert checker.checks_failed == 0


# --- tests: the fixture ----------------------------------------------------

AA, SO, MOL, KA, LC = (
    "aetherian-archive", "sanctum-ophidia", "maw-of-lorkhaj", "kynes-aegis",
    "lucent-citadel",
)

# filename -> what the page must show, written out by hand from the fixture data.
# two_piece: the Sets fact's 2-piece lines as a sighted reader sees them
# (docs/COMPLETE_2PC_SETS_PLAN.md §4.5); the SO Serpent builds are a tank (Deadly
# Strike) and a healer (Master Architect).
FIXTURE_PAGES = {
    f"{AA}-trash-builds-curative-herald-soldier-perfected-slivers-of-the-null-arca-spattering-disjunction.html": dict(
        boss_href="aetherian-archive.html#trash-builds", handle="", cls="Arcanist",
        details=["Pure class", "Assumed: Soldier of Apocrypha"], mundus="The Thief",
        mythic=("Velothi Ur-Mage's Amulet", "Worn by 2 of 3 players"), others=2,
        two_piece=["Merciless Charge Arena worn by 2 of 3"]),
    f"{AA}-varlariel-ass-shadow-siphon-perfected-slivers-of-the-null-arca-savage-werewolf.html": dict(
        boss_href="aetherian-archive.html#varlariel", handle="@ReapWell", cls="Nightblade",
        details=["Pure class", "Masteries: An Eye for Exploitation, Above and Beyond"], mundus="The Thief",
        mythic=("Shattered Paths Signet", "Worn by 3 of 3 players"), others=2,
        two_piece=["Merciless Charge Arena worn by 2 of 3"]),
    f"{SO}-the-serpent-ass-dawn-herald-deadly-strike-perfected-slivers-of-the-null-arca.html": dict(
        boss_href="sanctum-ophidia.html#the-serpent", handle="", cls="Arcanist",
        details=["+Assassination +Dawn's Wrath"], mundus="The Ritual",
        mythic=("Velothi Ur-Mage's Amulet", "Worn by 2 of 2 players"), others=1,
        two_piece=["Merciless Charge Arena worn by 2 of 2"]),
    f"{SO}-the-serpent-dawn-resto-spear-master-architect-perfected-pillagers-profit.html": dict(
        boss_href="sanctum-ophidia.html#the-serpent", handle="", cls="Templar",
        details=["Pure class"], mundus="The Thief", mythic=None, others=1,
        two_piece=["Ozezan the Inferno Monster worn by 2 of 2", "Grand Rejuvenation Arena worn by 2 of 2"]),
    f"{MOL}-trash-builds-ass-shadow-siphon-roar-of-alkosh-zens-redress.html": dict(
        boss_href="maw-of-lorkhaj.html#trash-builds", handle="@Ryllz91", cls="Nightblade",
        details=["No class skills slotted"], mundus="Unknown",
        mythic=("Shattered Paths Signet", "Worn by 3 of 3 players"), others=2,
        two_piece=[]),
    f"{MOL}-zhajhassa-the-forgotten-ardent-draconic-earthen-perfected-lucent-echoes-powerful-assault.html": dict(
        boss_href="maw-of-lorkhaj.html#zhajhassa-the-forgotten", handle="@Noobd0ver", cls="Dragonknight",
        details=["Pure class"], mundus="The Thief",
        mythic=("Cryptcanon Vestments", "Worn by 1 of 2 players"), others=1,
        two_piece=["Crushing Wall Arena worn by 1 of 2"]),
    f"{KA}-lord-falgravn-ass-shadow-siphon-perfected-slivers-of-the-null-arca-savage-werewolf.html": dict(
        boss_href="kyne's-aegis.html#lord-falgravn", handle="@TianRan1", cls="Nightblade",
        details=["Pure class"], mundus="The Thief",
        mythic=("Shattered Paths Signet", "Worn by 3 of 3 players"), others=2,
        two_piece=[]),
    f"{LC}-zilyesset---count-ryelaz-ardent-draconic-earthen-roar-of-alkosh-zens-redress.html": dict(
        boss_href="lucent-citadel.html#zilyesset---count-ryelaz", handle="", cls="Dragonknight",
        details=["Pure class"], mundus="Unknown",
        mythic=("Huntsman's Warmask", "Worn by 2 of 3 players"), others=2,
        two_piece=["Merciless Charge Arena worn by 3 of 3"]),
}

# 2-piece lines pinned word for word, as a sighted reader sees them (§4.5, §6.3).
# Oaxiltso: Nazaray and Ozezan the Inferno tie at 3 and the first name is shown.
# Ozara: the model also wore Merciless Charge in another entry and is not one of
# the 4. The Mage: the shown count takes the leader's wearers in any entry, group
# or role (7; the earlier rule showed 6). Overfiend Kazpian (u49, partition-28
# rescan): 11 of its 19 players wear Merciless Charge, so Crushing Wall (7) is no
# leader and no note is shown.
TWO_PIECE_EXACT_LINES = {
    "fixture": {name: want["two_piece"] for name, want in FIXTURE_PAGES.items()},
    "u48": {
        "rockgrove-oaxiltso-green-resto-siphon-perfected-pillagers-profit-spell-power-cure.html":
            ["Archdruid Devyric Monster worn by 1 of 7 · 3 wear Nazaray"],
        "sanctum-ophidia-ozara-ardent-ass-herald-aegis-caller-perfected-slivers-of-the-null-arca.html":
            ["Crushing Wall Arena worn by 1 of 5 · 4 wear Merciless Charge"],
        "aetherian-archive-the-mage-ardent-ass-herald-deadly-strike-perfected-slivers-of-the-null-arca.html":
            ["Crushing Wall Arena worn by 1 of 8 · 7 wear Merciless Charge"],
    },
    "u49": {
        "ossein-cage-overfiend-kazpian-ass-dawn-herald-perfected-slivers-of-the-null-arca-tide-born-wildstalker.html":
            ["Merciless Charge Arena worn by 11 of 19"],
    },
    "u50": {
        "ossein-cage-jynorah-and-skorkhif-herald-soldier-x-perfected-slivers-of-the-null-arca-spattering-disjunction.html":
            ["Crushing Wall Arena worn by 8 of 22 · 13 wear Merciless Charge"],
    },
}


def test_two_piece_exact_lines(rendered):
    r = rendered
    problems = []
    assert r.name in TWO_PIECE_EXACT_LINES, \
        f"no exact 2-piece lines for {r.name} (docs/UPDATE_FLIP.md step 2): add an entry, {{}} if none is pinned"
    for filename, want in sorted(TWO_PIECE_EXACT_LINES[r.name].items()):
        _labels, fact = _facts(r, filename)
        shown = [_text(li, visible=True) for li in fact.select("li.set-2pc-item")] if fact else None
        if shown != want:
            problems.append(f"{filename}: {shown} != {want}")
    assert not problems, _report(problems)


def test_fixture_covers_the_edge_cases(fixture_render):
    r = fixture_render
    assert sorted(r.build_pages) == sorted(FIXTURE_PAGES)
    bests = [b.best_player for b in r.builds]
    states = {b.get_class_summary()["state"] for b in r.builds}
    assert {"pure", "pure_assumed", "subclassed", "none_slotted"} <= states
    assert {p.role for p in bests} == {"dps", "healer", "tank"}
    assert any(p.class_name == "DragonKnight" for p in bests)
    assert any(p.player_name == "nil" for p in bests)
    assert any(not p.mundus for p in bests) and any(not p.abilities_bar2 for p in bests)
    mythic = r.f("mythic_set")
    assert any(
        mythic(b.best_player) and any(mythic(p) not in (None, mythic(b.best_player)) for p in b.all_players)
        for b in r.builds
    )
    masteries = [(p.class_name, p.class_masteries) for p in bests]
    assert ("Nightblade", ["An Eye for Exploitation", "Above and Beyond"]) in masteries
    assert ("Nightblade", []) in masteries
    assert sum(1 for _, m in masteries if m is None) == len(bests) - 2
    assert any("/" in b.boss_name for b in r.builds) and any("'" in b.trial_name for b in r.builds)


@pytest.mark.parametrize("filename", sorted(FIXTURE_PAGES))
def test_fixture_build_page_facts(fixture_render, filename):
    want = FIXTURE_PAGES[filename]
    soup = fixture_render.soup(filename)
    boxes = {_text(box.find("div", class_="label")): box for box in soup.select("div.info-box")}
    assert list(boxes) == ["Model player", "Class", "Mundus", "Sets"]

    crumbs = [a.get("href") for a in soup.select('nav[aria-label="Breadcrumb"] a')]
    assert crumbs[-1] == want["boss_href"]
    assert _text(boxes["Model player"].select_one(".player-handle")) == want["handle"]
    assert _text(boxes["Class"].find("div", class_="value")) == want["cls"]
    assert [_text(d) for d in boxes["Class"].find_all("div", class_="detail")] == want["details"]
    assert _text(boxes["Mundus"].find("div", class_="value"), visible=True) == want["mundus"]

    mythic_items = boxes["Sets"].select("li.set-mythic-item")
    if want["mythic"] is None:
        assert mythic_items == []
    else:
        name, title = want["mythic"]
        assert len(mythic_items) == 1
        assert _text(mythic_items[0].select_one("a.set-mythic"), visible=True) == name
        assert mythic_items[0].select_one("a.set-mythic")["title"] == title
        assert _text(mythic_items[0].select_one("span.tag-mythic")) == "Mythic"
    assert [_text(li, visible=True) for li in boxes["Sets"].select("li.set-2pc-item")] == want["two_piece"]
    assert _two_piece_problems(fixture_render, boxes["Sets"], fixture_render.build_pages[filename],
                               f"{filename} Sets") == []

    heading = [_text(h) for h in soup.find_all("h2") if _text(h).startswith("Other players")]
    assert heading == [f"Other players ({want['others']})"]
    assert "nil" not in [_text(h).lower() for h in soup.select(".player-handle")]


def test_assumed_line_with_two_names(fixture_render, tmp_path):
    """No fixture build has two assumed lines, so one is given them: the line is
    label first and each comma sits right after its name, with no space before it
    that a wrap could take."""
    original = next(b for b in fixture_render.builds if b.get_class_summary()["state"] == "pure_assumed")
    build = copy.copy(original)
    summary = dict(original.get_class_summary(), assumed=["Soldier of Apocrypha", "Curative Runeforms"])
    build.get_class_summary = lambda: summary
    pg = _OfflinePageGenerator(template_dir=str(ROOT / "templates"), output_dir=str(tmp_path),
                               update_prefix="u51", update_label="")
    pg.is_develop = False
    page = Path(pg.generate_build_page(build, "unknown"))
    soup = BeautifulSoup(page.read_text(encoding="utf-8"), "html.parser")
    box = next(b for b in soup.select("div.info-box") if _text(b.find("div", class_="label")) == "Class")

    assert _class_problems(box, build, page.name) == []
    line = box.find("div", class_="detail-assumed")
    assert _text(line) == "Assumed: Soldier of Apocrypha, Curative Runeforms"
    assert [str(n) for n in line.contents if isinstance(n, str)] == ["Assumed: ", ", "]


def test_one_player_build_shows_no_share_anywhere(fixture_render, tmp_path):
    """No fixture build has one player, so one is made from a build whose
    mythic share and only 2-piece line each count 3 players, by keeping only
    its model player. The mythic and the 2-piece set are still listed and
    tagged, but no share shows, in visible, title or sr-only text, on the build
    page, the trial table, the Build Finder or the card."""
    r = fixture_render
    original = next(b for b in r.builds if (r.f("mythic_share")(b) or {}).get("total") == 3
                    and [line["total"] for line in r.f("two_piece_share")(b)] == [3])
    build = copy.copy(original)
    build.all_players = [original.best_player]
    build.count = build.report_count = 1
    pg = _OfflinePageGenerator(template_dir=str(ROOT / "templates"), output_dir=str(tmp_path),
                               update_prefix="u51", update_label="")
    pg.is_develop = False
    share = pg.env.filters["mythic_share"](build)
    assert share == {"name": r.f("mythic_share")(original)["name"], "worn_by": None, "total": None}
    lines = pg.env.filters["two_piece_share"](build)
    assert lines == [dict(line, worn_by=None, total=None, leader_name=None, leader_worn_by=None)
                     for line in r.f("two_piece_share")(original)]

    surfaces = [
        ("build page", pg.generate_build_page(build, "unknown"), "div.info-box.info-sets", True),
        ("trial table", pg.generate_trial_page(build.trial_name, {build.boss_name: [build]}),
         'td[data-label="Signature sets"]', False),
        ("Build Finder", pg.generate_build_finder_page([build]), 'td[data-label="Signature Sets"]', False),
    ]
    filters = SimpleNamespace(f=lambda name: pg.env.filters[name])  # all the _problems helpers read
    for where, path, selector, share_visible in surfaces:
        html = Path(path).read_text(encoding="utf-8")
        assert not ONE_PLAYER_SHARE.search(html), where
        scopes = BeautifulSoup(html, "html.parser").select(selector)
        assert len(scopes) == 1, (where, len(scopes))
        assert _mythic_problems(filters, scopes[0], build, where, share_visible) == []
        said = [scopes[0].get_text()] + [tag["title"] for tag in scopes[0].select("[title]")]
        assert not [text for text in said if "worn" in text.lower()], where   # sr-only text included
        if where == "build page":
            assert _two_piece_problems(filters, scopes[0], build, where) == []
            assert [_text(li, visible=True) for li in scopes[0].select("li.set-2pc-item")] == \
                [f"{line['name']} {line['kind']}" for line in lines]

    card = pg._build_card(build, aggregated=False)
    assert card["mythic"] == {"name": share["name"], "worn_by": None, "total": None}
    stem = Path(PageGenerator.build_page_filename(build)).stem
    assert pg._cards_used[stem] == pg._card_name(stem, card)  # that card was drawn, not the site card
    assert (tmp_path / pg.CARD_DIR / pg._cards_used[stem]).is_file()


def test_a_failing_two_piece_lookup_costs_only_the_lines(fixture_render, tmp_path, monkeypatch, caplog):
    """two_piece_share never raises: when the game data lookup fails, the build
    page is still written, with its signature sets and mythic and no 2-piece
    line, and one ERROR names the page (a raise would drop the page while the
    sitemap lists it, and the pre-deploy guard would block every deploy)."""
    r = fixture_render
    build = next(b for b in r.builds if r.f("two_piece_share")(b) and r.f("mythic_share")(b))

    def fail(self, gear):
        raise RuntimeError("bundle mismatch")

    monkeypatch.setattr(GameData, "complete_two_piece_sets", fail)
    pg = _OfflinePageGenerator(template_dir=str(ROOT / "templates"), output_dir=str(tmp_path),
                               update_prefix="u51", update_label="", write_cards=False)
    pg.is_develop = False
    with caplog.at_level(logging.ERROR):
        page = Path(pg.generate_build_page(build, "unknown"))
    facts = BeautifulSoup(page.read_text(encoding="utf-8"), "html.parser").select("div.info-box.info-sets")
    assert len(facts) == 1
    filters = SimpleNamespace(f=lambda name: pg.env.filters[name])
    assert _signature_set_problems(facts[0], build, page.name) == []
    assert _mythic_problems(filters, facts[0], build, page.name, share_visible=True) == []
    assert facts[0].select("li.set-2pc-item, .tag-2pc, .set-share") == []
    errors = [rec.getMessage() for rec in caplog.records if rec.levelno >= logging.ERROR]
    assert len(errors) == 1 and page.name in errors[0] and "bundle mismatch" in errors[0], errors


def _media_blocks(css: str, query: str) -> List[str]:
    """The bodies of the @media <query> { ... } blocks in css (comments removed)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    blocks = []
    for match in re.finditer(r"@media\s*" + re.escape(query) + r"\s*\{", css):
        depth, start = 1, match.end()
        i = start
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        blocks.append(css[start:i - 1])
    return blocks


def _page_css(path: Path) -> str:
    """A page's inline CSS, comments removed."""
    html = path.read_text(encoding="utf-8")
    return re.sub(r"/\*.*?\*/", "", "".join(re.findall(r"<style>(.*?)</style>", html, re.DOTALL)), flags=re.DOTALL)


def test_sets_fact_spans_the_facts_row_up_to_768px(fixture_render):
    """At 768px and narrower a per-boss build page's Sets fact, the longest
    (2-piece lines and their notes), takes the whole facts row instead of one
    ~147px column; wider screens keep their 2- and 4-column grids. Top Builds
    build pages list no 2-piece sets and keep their grid."""
    css = _page_css(fixture_render.out / sorted(FIXTURE_PAGES)[0])
    rule = re.compile(r"\.build-head \.info-sets\s*\{\s*grid-column:\s*1 / -1;\s*\}")
    spans = re.compile(r"\.info-sets\b[^{]*\{[^}]*grid-column")
    phones = _media_blocks(css, "(max-width: 768px)")
    assert [len(rule.findall(block)) for block in phones].count(1) == 1, phones
    assert len(rule.findall(css)) == 1
    assert len(spans.findall(css)) == 1
    tldr = sorted(fixture_render.tldr_pages)
    assert tldr and not [name for name in tldr if spans.search(_page_css(fixture_render.out / name))]


def test_a_leader_note_wraps_as_one_unit(fixture_render):
    """The note "13 wear Merciless Charge" (span.set-share-note, checked by
    _two_piece_problems) is an inline-block: it moves to the next line whole
    instead of leaving the rival's name, or half of it, at the start of a line,
    where it reads as one more set, and wraps inside itself only when wider
    than the line, so it never pushes the page sideways."""
    css = _page_css(fixture_render.out / sorted(FIXTURE_PAGES)[0])
    rules = [" ".join(body.split()) for body in re.findall(r"\.set-share-note\s*\{([^}]*)\}", css)]
    assert rules == ["display: inline-block;"]


ABOUT_TWO_PIECE = (
    "but the mythic is not part of what makes a build. Build pages also list the top player's complete "
    "2-piece sets, such as a monster set's head and shoulders or an arena weapon pair (a two-hander counts "
    "as both), and, when more than one player used the build, how many of them wore each (a player who "
    "wore several counts for each). Like the mythic, they are not part of what makes a build; a single "
    "monster piece shows only in the gear table. This is not a how-to site."
)


def test_about_page_says_what_the_two_piece_lines_mean(fixture_render):
    assert ABOUT_TWO_PIECE in _text(fixture_render.soup("about.html"))


def test_fixture_home_tiles(fixture_render):
    """Tiles are named by their h3 and described by their content; the role's
    sr-only text and the build name are separate words."""
    soup = fixture_render.soup("index.html")
    roles = [_text(t.find("div")) for t in soup.select(".tile-role")]
    assert roles and all(re.match(r"(DPS|Healer|Tank|Trash) \S", t) for t in roles), roles
    tiles = soup.select("a.tile")
    assert tiles
    for tile in tiles:
        assert not tile.has_attr("aria-label")
        assert soup.find(id=tile["aria-labelledby"]).name == "h3"
        refs = tile.get("aria-describedby", "").split()
        assert refs and all(tile.find(id=ref) is not None for ref in refs)


def test_fixture_deployment_check_3_is_deterministic(fixture_render):
    """C3 samples the first 10 build pages by name and passes; the empty-mundus
    pages among them are warnings (data, not broken markup)."""
    r = fixture_render
    pages = {**r.build_pages, **r.tldr_pages}
    first_ten = sorted(pages)[:10]
    expected = sorted(
        name[:-5][:50] for name in first_ten if not pages[name].best_player.mundus
    )
    checker = DeploymentChecker(str(r.out))
    assert checker.check_3_build_pages(), checker.errors
    warned = sorted(
        w.split("WARNING: ", 1)[1].split(": Mundus is Unknown")[0].removesuffix("...")
        for w in checker.warnings if ": Mundus is Unknown" in w
    )
    assert warned == expected
    assert expected  # the fixture has empty-mundus pages in the sample


def _one_trial_mundus(out, trial_slug, shown):
    """Replace the trial's build pages in out with len(shown) copies of its first
    one, each showing the given Mundus value."""
    pages = sorted(p for p in out.glob(f"{trial_slug}-*.html"))
    assert pages, trial_slug
    template = pages[0].read_text(encoding="utf-8")
    for page in pages:
        page.unlink()
    value = re.compile(r'(<div class="label">Mundus</div>\s*<div class="value">).*?(</div>)', re.S)
    for i, mundus in enumerate(shown):
        html, n = value.subn(lambda m: m.group(1) + mundus + m.group(2), template)
        assert n == 1
        (out / f"{trial_slug}-copy-{i:02d}.html").write_text(html, encoding="utf-8")


UNKNOWN = '<span class="muted">Unknown</span>'
KNOWN = '<a href="https://eso-hub.com/en/mundus-stones/the-thief">The Thief<span class="sr-only"> (opens in new tab)</span></a>'


@pytest.mark.parametrize("trial, unknown, total, passes", [
    ("aetherian-archive", 4, 5, True),     # 80% is data, not broken
    ("aetherian-archive", 5, 5, False),
    ("aetherian-archive", 4, 4, True),     # too few pages to judge
    ("lucent-citadel", 6, 6, False),       # outside the 10-page sample
    ("kynes-aegis", 6, 6, False),          # file names drop the apostrophe
])
def test_check_3_fails_when_most_of_a_trials_pages_have_no_mundus(fixture_render, tmp_path, trial, unknown, total, passes):
    """A few Unknown pages are data (warnings); Unknown on more than 80% of one
    trial's build pages (at least 5) is what a broken buff query looks like, so C3
    fails, whichever trial it is."""
    out = tmp_path / "out"
    shutil.copytree(fixture_render.out, out)
    _one_trial_mundus(out, trial, [UNKNOWN] * unknown + [KNOWN] * (total - unknown))
    checker = DeploymentChecker(str(out))
    assert checker.check_3_build_pages() is passes, checker.errors
    broken = [e for e in checker.errors if "mundus detection may be broken" in e]
    if passes:
        assert not broken
    else:
        assert len(broken) == 1 and f"Mundus is Unknown on {unknown} of {total} build pages" in broken[0], broken


def test_predeploy_guard_on_a_real_render_with_the_real_root_router(fixture_render, tmp_path):
    """The workflow's last check before publishing, on real generator output and
    the real router page: it passes as rendered, and fails when a build page did
    not render or the root page was not regenerated (the committed one)."""
    project = tmp_path / "project"
    (project / "data").mkdir(parents=True)
    config = json.loads((ROOT / "data" / "update_config.json").read_text(encoding="utf-8"))
    config["active_update"] = "u51"   # the fixture renders u51, whatever is active today
    config_path = project / "data" / "update_config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")

    out = tmp_path / "output"
    shutil.copytree(fixture_render.out, out / "u51")
    pg = PageGenerator(template_dir=str(ROOT / "templates"), output_dir=str(out / "u51"),
                       update_prefix="u51", update_label="Update 51", write_cards=False)
    pg.project_root = project
    pg.generate_router_page("1.0.0")
    args = [str(out), "--config", str(config_path), "--current-prefix", "u51"]
    assert predeploy_guard(args) == 0

    committed_root = (ROOT / "output" / "index.html")
    if committed_root.is_file() and "u51/index.html" not in committed_root.read_text(encoding="utf-8"):
        shutil.copy2(committed_root, out / "index.html")   # root pages not regenerated
        assert predeploy_guard(args) == 1
        pg.generate_router_page("1.0.0")
        assert predeploy_guard(args) == 0

    (out / "u51" / sorted(fixture_render.build_pages)[0]).unlink()   # a page that failed to render
    assert predeploy_guard(args) == 1


# --- social cards (bead nww.14) ------------------------------------------------

CARD_URL = re.compile(r"^https://esobuild\.com/(u\d+)/cards/([a-z0-9-]+-[0-9a-f]{10}\.png)$")


def _meta(soup, attr: str, name: str):
    tag = soup.find("meta", attrs={attr: name})
    return tag.get("content") if tag else None


def _all_pages(r: Rendered) -> List[str]:
    return sorted(p.name for p in r.out.glob("*.html"))


def test_every_page_has_its_own_card_url(rendered):
    """og:image and twitter:image agree, are absolute card URLs under the update,
    carry alt text, and no two pages share a card."""
    seen: Dict[str, str] = {}
    problems = []
    for name in _all_pages(rendered):
        soup = rendered.soup(name)
        og, tw = _meta(soup, "property", "og:image"), _meta(soup, "name", "twitter:image")
        m = CARD_URL.match(og or "")
        if not m or m.group(1) != rendered.pg.update_prefix:
            problems.append(f"{name}: og:image {og!r}")
            continue
        if tw != og:
            problems.append(f"{name}: twitter:image {tw!r} != og:image")
        for attr, key in (("property", "og:image:alt"), ("name", "twitter:image:alt")):
            if not (_meta(soup, attr, key) or "").strip():
                problems.append(f"{name}: empty {key}")
        if m.group(2) in seen:
            problems.append(f"{name}: shares its card with {seen[m.group(2)]}")
        seen[m.group(2)] = name
    assert not problems, _report(problems)


def test_fixture_cards_exist_and_are_1200x630(fixture_render):
    from PIL import Image

    r = fixture_render
    problems = []
    for name in _all_pages(r):
        card = CARD_URL.match(_meta(r.soup(name), "property", "og:image")).group(2)
        path = r.out / "cards" / card
        if not path.is_file():
            problems.append(f"{name}: {card} not written")
            continue
        with Image.open(path) as im:
            if im.size != (1200, 630) or im.format != "PNG":
                problems.append(f"{name}: {card} is {im.format} {im.size}")
    assert not problems, _report(problems)


def test_archive_renders_write_no_cards(rendered):
    if rendered.name != "fixture":
        assert not (rendered.out / "cards").exists()


def test_build_page_descriptions_use_the_roles_metric(fixture_render):
    """A healer's page speaks of HPS and a tank's of CPM, not DPS."""
    r = fixture_render
    problems = []
    for name, build in {**r.build_pages, **r.tldr_pages}.items():
        bp = build.best_player
        unit = bp.get_primary_metric_name()
        soup = r.soup(name)
        texts = {
            "description": _meta(soup, "name", "description"),
            "og:description": _meta(soup, "property", "og:description"),
            "twitter:description": _meta(soup, "name", "twitter:description"),
            "og:image:alt": _meta(soup, "property", "og:image:alt"),
        }
        metric = f"{r.pg._format_metric(bp.get_primary_metric())} {unit}" if bp.get_primary_metric() else None
        for key, text in texts.items():
            if metric and metric not in (text or ""):
                problems.append(f"{name}: {key} lacks {metric!r}: {text!r}")
            if unit != "DPS" and re.search(r"\bDPS\b", text or ""):
                problems.append(f"{name}: {key} says DPS for a {unit} player: {text!r}")
    assert any(b.best_player.get_primary_metric_name() != "DPS" for b in r.build_pages.values())
    assert not problems, _report(problems)


def test_card_names_follow_content_and_prune_keeps_used(tmp_path):
    """The same content gives the same card file; new content a new one. Pruning
    removes only cards no page uses, and only after generate_all_pages."""
    path, update = _dataset("fixture")
    out = tmp_path / update
    out.mkdir()
    shutil.copy2(path, out / "builds.json")
    builds = DataStore(builds_file=str(out / "builds.json")).get_all_builds()

    def generator():
        pg = _OfflinePageGenerator(template_dir=str(ROOT / "templates"), output_dir=str(out),
                                   update_prefix=update, update_label="Update 51")
        pg.is_develop = False
        return pg

    pg = generator()
    pg.generate_all_pages(builds, "unknown")
    cards = sorted(p.name for p in (out / "cards").iterdir())
    stale = out / "cards" / "rockgrove-0000000000.png"
    stale.write_bytes(b"old")

    partial = generator()
    partial.generate_about_page()
    assert partial.prune_social_cards() == 0 and stale.exists()

    again = generator()
    again.generate_all_pages(builds, "unknown")
    assert again.prune_social_cards() == 1 and not stale.exists()
    assert sorted(p.name for p in (out / "cards").iterdir()) == cards

    relabelled = generator()
    relabelled.update_label = "Update 52"
    relabelled.generate_about_page()
    about = [c for c in relabelled._cards_used.values()]
    assert about and about[0] not in cards


def test_router_uses_the_site_card(tmp_path):
    out = tmp_path / "u51"
    pg = _OfflinePageGenerator(template_dir=str(ROOT / "templates"), output_dir=str(out),
                               update_prefix="u51", update_label="Update 51")
    soup = BeautifulSoup(Path(pg.generate_router_page()).read_text(encoding="utf-8"), "html.parser")
    og = _meta(soup, "property", "og:image")
    m = CARD_URL.match(og or "")
    assert m and m.group(2).startswith("site-"), og
    assert (out / "cards" / m.group(2)).is_file()
    assert _meta(soup, "name", "twitter:image") == og


def test_top_builds_trials_are_ordered_newest_first(rendered):
    """A set's order changes from process to process; the cards and the page
    show this list, so it must not (else every run publishes new card URLs)."""
    ids = BuildAnalyzer._trial_ids()
    for builds in rendered.aggregated.values():
        for b in builds:
            assert b.trials_appeared_in == sorted(b.trials_appeared_in, key=lambda t: (-ids.get(t, 0), t))


def test_top_builds_page_and_card_name_the_trials_ranked(rendered):
    trials = BuildAnalyzer().top_builds_trials(rendered.builds)
    if not trials:
        pytest.skip("no trial from Sunspire on")
    scope = f"from {trials[0]} to {trials[-1]}" if len(trials) > 1 else f"in {trials[0]}"
    soup = rendered.soup("tldr-top-builds.html")
    assert f"The most common builds by role, {scope}" in _text(soup)
    alt = _meta(soup, "property", "og:image:alt")
    assert scope in alt and f"{len(trials)} trials" in alt and "every trial" not in alt


def test_build_page_meta_description_counts_reports(rendered):
    problems = []
    for name in _sample(rendered):
        build = {**rendered.build_pages, **rendered.tldr_pages}[name]
        n = build.report_count
        want = f"Seen in {n} top ESO Logs report{'s' if n != 1 else ''}."
        got = _meta(rendered.soup(name), "name", "description") or ""
        if want not in got:
            problems.append(f"{name}: {got!r} lacks {want!r}")
    assert not problems, _report(problems)


def test_top_builds_build_pages_describe_themselves(fixture_render):
    r = fixture_render
    for name, build in r.tldr_pages.items():
        soup = r.soup(name)
        for text in (_meta(soup, "property", "og:title"), _meta(soup, "name", "description"),
                     _meta(soup, "property", "og:description")):
            assert "Top Builds" in text, (name, text)
            assert f"{build.trial_name} {build.boss_name}" not in text, (name, text)


def test_json_ld_uses_the_roles_metric(fixture_render):
    r = fixture_render
    checked = 0
    for name, build in r.build_pages.items():
        unit = build.best_player.get_primary_metric_name()
        if unit == "DPS":
            continue
        ld = [json.loads(t.string) for t in r.soup(name).find_all("script", type="application/ld+json")
              if '"HowTo"' in (t.string or "")]
        assert ld, name
        assert unit in ld[0]["description"] and "DPS" not in ld[0]["description"]
        assert ld[0]["estimatedCost"]["description"] == f"{unit} Performance"
        checked += 1
    assert checked


def _fixture_out(tmp_path):
    path, update = _dataset("fixture")
    out = tmp_path / update
    out.mkdir()
    shutil.copy2(path, out / "builds.json")
    return out, DataStore(builds_file=str(out / "builds.json")).get_all_builds()


def _gen(out, **kw):
    pg = _OfflinePageGenerator(template_dir=str(ROOT / "templates"), output_dir=str(out),
                               update_prefix="u51", update_label="Update 51", **kw)
    pg.is_develop = False
    return pg


def test_prune_keeps_cards_that_pages_on_disk_link_to(tmp_path):
    """A page left from an earlier run (its build is gone) keeps its card."""
    out, builds = _fixture_out(tmp_path)
    _gen(out).generate_all_pages(builds, "unknown")
    gone = builds[0]
    page = out / PageGenerator.build_page_filename(gone)
    card = CARD_URL.match(_meta(BeautifulSoup(page.read_text(encoding="utf-8"), "html.parser"),
                                "property", "og:image")).group(2)
    rest = [b for b in builds if PageGenerator.build_page_filename(b) != page.name]
    pg = _gen(out)
    pg.generate_all_pages(rest, "unknown")
    pg.prune_social_cards()
    assert page.exists() and (out / "cards" / card).exists()


def test_a_card_that_fails_uses_the_site_card_and_is_retried(tmp_path, monkeypatch):
    from src.eso_build_o_rama import social_cards

    out, builds = _fixture_out(tmp_path)
    real = social_cards.render_card

    def broken(card, out_path=None):
        if card["kind"] != "site":
            raise ValueError("boom")
        return real(card, out_path)

    monkeypatch.setattr(social_cards, "render_card", broken)
    page = Path(_gen(out).generate_about_page())
    soup = BeautifulSoup(page.read_text(encoding="utf-8"), "html.parser")
    og = _meta(soup, "property", "og:image")
    assert CARD_URL.match(og).group(2).startswith("site-")
    assert [p.name for p in (out / "cards").iterdir()] == [CARD_URL.match(og).group(2)]
    # the alt describes the picture shown: the site card, not the About card
    assert _meta(soup, "property", "og:image:alt") == PageGenerator._SITE_ALT["site"] + "."
    assert _meta(soup, "name", "twitter:image:alt") == PageGenerator._SITE_ALT["site"] + "."

    pg = _gen(out)
    build = builds[0]
    page = Path(pg.generate_build_page(build, "unknown"))
    soup = BeautifulSoup(page.read_text(encoding="utf-8"), "html.parser")
    assert CARD_URL.match(_meta(soup, "property", "og:image")).group(2).startswith("site-")
    assert _meta(soup, "property", "og:image:alt") == PageGenerator._SITE_ALT["site"] + "."

    monkeypatch.setattr(social_cards, "render_card", real)
    page = Path(_gen(out).generate_about_page())
    og = _meta(BeautifulSoup(page.read_text(encoding="utf-8"), "html.parser"), "property", "og:image")
    assert CARD_URL.match(og).group(2).startswith("about-")
    assert (out / "cards" / CARD_URL.match(og).group(2)).is_file()


def test_no_image_tags_when_no_card_can_be_drawn(tmp_path, monkeypatch):
    from src.eso_build_o_rama import social_cards

    out, builds = _fixture_out(tmp_path)
    monkeypatch.setattr(social_cards, "render_card", lambda *a, **k: 1 / 0)
    pg = _gen(out)
    soup = BeautifulSoup(Path(pg.generate_trial_page(builds[0].trial_name, {builds[0].boss_name: [builds[0]]}))
                         .read_text(encoding="utf-8"), "html.parser")
    assert _meta(soup, "property", "og:image") is None and _meta(soup, "name", "twitter:image") is None
    assert not list((out / "cards").glob("*")) if (out / "cards").exists() else True


def test_updates_page_has_its_own_card(tmp_path):
    out = tmp_path / "u51"
    pg = _gen(out)
    soup = BeautifulSoup(Path(pg.generate_updates_page()).read_text(encoding="utf-8"), "html.parser")
    og = _meta(soup, "property", "og:image")
    assert CARD_URL.match(og).group(2).startswith("updates-") and _meta(soup, "name", "twitter:image") == og
    assert (out / "cards" / CARD_URL.match(og).group(2)).is_file()
    config = json.loads((ROOT / "data" / "update_config.json").read_text())["updates"]
    labels = [u["label"] for u in config.values()]
    n = len(labels)
    assert _meta(soup, "property", "og:image:alt") == (
        f"Updates: top trial builds for each game update, from {labels[0]} to {labels[-1]} "
        f"({n} update{'s' if n != 1 else ''}).")


def test_a_build_page_whose_card_data_fails_keeps_its_description(tmp_path, monkeypatch):
    """The site-card fallback still gives og:description and twitter:description
    (the page's meta description), never an empty one."""
    out, builds = _fixture_out(tmp_path)
    pg = _gen(out)
    monkeypatch.setattr(pg, "_build_card", lambda *a, **k: 1 / 0)
    soup = BeautifulSoup(Path(pg.generate_build_page(builds[0], "unknown")).read_text(encoding="utf-8"), "html.parser")
    meta = _meta(soup, "name", "description")
    assert meta and _meta(soup, "property", "og:description") == meta == _meta(soup, "name", "twitter:description")


def test_prune_deletes_only_card_files(tmp_path):
    out, builds = _fixture_out(tmp_path)
    pg = _gen(out)
    pg.generate_all_pages(builds, "unknown")
    cards = out / "cards"
    for name in ("notes.txt", ".gitkeep", "logo.png", "old-0123456789.png", "old-0123456789.png.tmp"):
        (cards / name).write_text("x")
    pg.prune_social_cards()
    left = {p.name for p in cards.iterdir()}
    assert {"notes.txt", ".gitkeep", "logo.png"} <= left
    assert not {"old-0123456789.png", "old-0123456789.png.tmp"} & left


def test_card_names_ignore_missing_art_entries(tmp_path):
    """A trial with no art mapping has art ''; its card name must not depend on
    the project root directory (whose size changes as files come and go)."""
    pg = _gen(tmp_path / "u51")
    pg.project_root = tmp_path
    card = {"kind": "trial", "trial": "Some New Trial", "art": [""]}
    first = pg._card_name("some-new-trial", card)
    for i in range(40):
        (tmp_path / f"entry-{i}").write_text("x")
    assert pg._card_name("some-new-trial", card) == first


def test_site_alt_counts_are_singular_for_one(tmp_path):
    pg = _gen(tmp_path / "u51")
    alt = pg._site_social("top_builds", "t", builds=1, trials=1, scope="in Ossein Cage")["social_image_alt"]
    assert alt.endswith("(1 build, 1 trial).") and "trials)" not in alt
    alt = pg._site_social("finder", "f", builds=2, classes=1, roles=3)["social_image_alt"]
    assert alt.endswith("(2 builds, 1 class, 3 roles).")


def test_top_builds_count_each_player_and_report_once(tmp_path):
    """A report covers a whole run and a player fights every boss: Top Builds
    ranks by entries summed over bosses, but counts players and reports once."""
    def player(handle, report):
        return PlayerBuild(player_name=handle, character_name=handle.strip("@"), class_name="Nightblade",
                           role="dps", dps=100000.0, report_code=report)

    def part(boss, players):
        return CommonBuild(build_slug="ass-shadow-siphon-a-b", subclasses=["Ass", "Shadow", "Siphon"],
                           sets=["A", "B"], count=len(players), report_count=len({p.report_code for p in players}),
                           best_player=players[0], all_players=players, trial_name="Lucent Citadel",
                           boss_name=boss)

    one, two = player("@one", "R1"), player("@two", "R1")
    parts = [part("Count Ryelaz and Zilyesset", [one, two]), part("Orphic Shattered Shard", [one, two]),
             part("Xoryn", [player("@one", "R2")])]
    agg = BuildAnalyzer().aggregate_builds_across_trials(parts)["dps"][0]
    assert (agg.count, agg.unique_players, agg.report_count) == (5, 2, 2)
    pg = _gen(tmp_path / "u51")
    card = pg._build_card(agg, True)
    assert (card["players"], card["reports"]) == (2, 2)
    assert "Seen in 2 top ESO Logs reports." in pg._get_meta_description(agg, aggregated=True)
    assert "2 players in 2 reports" in pg._build_social(agg, "tldr-x.html", aggregated=True)["social_description"]


def _freq_player(handle, report):
    return PlayerBuild(player_name=handle, character_name=handle.strip("@"), class_name="Nightblade",
                       role="dps", dps=100000.0, report_code=report)


def _freq_build(slug, players, boss="Xoryn"):
    return CommonBuild(build_slug=slug, subclasses=["Ass", "Shadow", "Siphon"], sets=["A", "B"],
                       count=len(players), report_count=len({p.report_code for p in players}),
                       best_player=players[0], all_players=players, trial_name="Lucent Citadel", boss_name=boss)


def _frequency_cells(path):
    soup = BeautifulSoup(Path(path).read_text(encoding="utf-8"), "html.parser")
    return [td.get_text(" ", strip=True) for td in soup.select('td[data-label="Frequency"]')]


def test_frequency_cells_lead_with_entries_when_a_player_has_several(tmp_path):
    """Tables sort on entries. A row where a player has several leads with the
    entries, then counts players and reports once (the numbers the mythic
    share, card and build page use); other rows read as before."""
    repeat = _freq_build("ass-shadow-siphon-a-b", [_freq_player("@one", "R1"), _freq_player("@one", "R2"),
                                                   _freq_player("@two", "R2")])
    plain = _freq_build("ass-shadow-siphon-c-d", [_freq_player("@three", "R1"), _freq_player("@four", "R2")])
    pg = _gen(tmp_path / "u51")
    assert pg._frequency(repeat) == {"entries": 3, "players": 2, "reports": 2}
    cells = _frequency_cells(pg.generate_trial_page("Lucent Citadel", {"Xoryn": [repeat, plain]}))
    assert cells == ["3 entries 2 players 2 reports", "2 players 2 reports"]

    one, two = _freq_player("@one", "R1"), _freq_player("@two", "R1")
    parts = [_freq_build("ass-shadow-siphon-a-b", [one, two], "Count Ryelaz and Zilyesset"),
             _freq_build("ass-shadow-siphon-a-b", [one, two], "Orphic Shattered Shard"),
             _freq_build("ass-shadow-siphon-a-b", [_freq_player("@one", "R2")])]
    agg = BuildAnalyzer().aggregate_builds_across_trials(parts)
    cells = _frequency_cells(pg.generate_tldr_summary_page(agg, parts))
    assert cells == ["5 entries 2 players 2 reports"]      # ranked by the 5, as shown


def test_top_builds_skip_incomplete_player_lists():
    """A part whose stored list is shorter than its count (players that failed
    to load) cannot be counted: Top Builds falls back to entries and summed
    reports, as the per-boss pages do, rather than undercount."""
    whole = _freq_build("ass-shadow-siphon-a-b", [_freq_player("@one", "R1"), _freq_player("@two", "R1")],
                        "Count Ryelaz and Zilyesset")
    short = _freq_build("ass-shadow-siphon-a-b", [_freq_player("@one", "R2")])
    short.count, short.report_count = 6, 5
    agg = BuildAnalyzer().aggregate_builds_across_trials([whole, short])["dps"][0]
    assert (agg.count, agg.unique_players, agg.report_count) == (8, 0, 6)
    assert PageGenerator._frequency(agg) == {"entries": 8, "players": 8, "reports": 6}


def test_a_count_that_was_never_set_is_the_stored_list(tmp_path):
    """A build created without a count counts its stored players, so the
    tables, their sort order, the Build Finder, Top Builds totals and the
    meta line all agree."""
    def unset(slug, players, boss="Xoryn"):
        return CommonBuild(build_slug=slug, subclasses=["Ass", "Shadow", "Siphon"], sets=["A", "B"],
                           report_count=len({p.report_code for p in players}), best_player=players[0],
                           all_players=players, trial_name="Lucent Citadel", boss_name=boss)
    build = unset("ass-shadow-siphon-a-b", [_freq_player("@one", "R1"), _freq_player("@one", "R2"),
                                            _freq_player("@two", "R2")])
    assert build.count == 3 and CommonBuild(count=None).count == 0
    small = _freq_build("ass-shadow-siphon-c-d", [_freq_player("@three", "R1"), _freq_player("@four", "R1")])
    pg = _gen(tmp_path / "u51")
    assert _frequency_cells(pg.generate_trial_page("Lucent Citadel", {"Xoryn": [small, build]})) == \
        ["3 entries 2 players 2 reports", "2 players 1 report"]          # sorted on entries
    soup = BeautifulSoup(Path(pg.generate_build_page(build, "u51")).read_text(encoding="utf-8"), "html.parser")
    assert soup.select_one(".build-head .page-meta").get_text(" ", strip=True).endswith(
        "3 entries from 2 players in 2 reports")
    assert [r["count"] for r in pg._build_finder_rows([build])] == [3]
    parts = [unset("ass-shadow-siphon-a-b", [_freq_player("@one", "R1"), _freq_player("@two", "R1")],
                   "Count Ryelaz and Zilyesset"),
             unset("ass-shadow-siphon-a-b", [_freq_player("@three", "R2"), _freq_player("@four", "R2"),
                                             _freq_player("@five", "R3")])]
    agg = BuildAnalyzer().aggregate_builds_across_trials(parts)["dps"][0]
    assert (agg.count, agg.unique_players, agg.report_count) == (5, 5, 3)


def test_top_builds_build_pages_name_top_builds_in_structured_data(fixture_render):
    r = fixture_render
    assert r.tldr_pages
    for name, build in r.tldr_pages.items():
        soup = r.soup(name)
        lds = [json.loads(t.string) for t in soup.find_all("script", type="application/ld+json")]
        crumbs = next(d for d in lds if d["@type"] == "BreadcrumbList")["itemListElement"]
        assert [c["name"] for c in crumbs] == ["Home", "Top Builds", build.get_display_name()]
        assert crumbs[2]["item"].endswith(f"tldr-{build.build_slug}.html")
        howto = next(d for d in lds if d["@type"] == "HowTo")
        assert howto["name"].endswith("Build - Top Builds") and build.boss_name not in howto["description"]
        keywords = _meta(soup, "name", "keywords")
        assert "Top Builds" in keywords and f"{build.trial_name} {build.boss_name} build" not in keywords
        meta = soup.select_one(".build-head .page-meta").get_text(" ", strip=True)
        if build.unique_players and build.unique_players != build.count:
            assert f"{build.count} entries from {build.unique_players} players" in meta


def test_top_builds_index_describes_itself(rendered):
    soup = rendered.soup("tldr-top-builds.html")
    for value in (_meta(soup, "name", "description"), _meta(soup, "property", "og:description"),
                  _meta(soup, "name", "twitter:description")):
        assert value.startswith("The most common Elder Scrolls Online trial builds by role")
        assert "Top Builds builds" not in value and "Top Builds boss" not in value


def test_build_alt_leaves_out_names_the_card_cannot_show(fixture_render):
    r = fixture_render
    build = copy.copy(next(iter(r.build_pages.values())))
    build.best_player = copy.copy(build.best_player)
    build.best_player.player_name = "@龍の騎士"
    alt = r.pg._build_social(build, "x.html")["social_image_alt"]
    assert "龍" not in alt


def test_build_cards_carry_the_masteries_seen(fixture_render):
    """The card and its alt text name the best player's masteries; a build
    without any leaves the card data (and so the card's name) as it was."""
    r = fixture_render
    builds = [b for b in r.build_pages.values() if b.best_player]
    seen = [b for b in builds if b.best_player.class_masteries]
    unseen = [b for b in builds if not b.best_player.class_masteries]
    assert seen and unseen
    build = seen[0]
    masteries = list(build.best_player.class_masteries)
    assert r.pg._build_card(build, False)["masteries"] == masteries
    soup = r.soup(PageGenerator.build_page_filename(build))
    alt = _meta(soup, "property", "og:image:alt")
    assert "Masteries: " + ", ".join(masteries) in alt
    assert _meta(soup, "name", "twitter:image:alt") == alt
    assert "masteries" not in r.pg._build_card(unseen[0], False)


# --- tests: canonical URLs, og:url and JSON-LD -----------------------------

LD_ENTITIES = ("&#", "&amp;", "&quot;", "&apos;", "&lt;", "&gt;")
SITEMAP_LOC = "{http://www.sitemaps.org/schemas/sitemap/0.9}loc"


def _site_root(r: Rendered) -> str:
    """The site's root URL, written out here rather than asked of the generator."""
    return "https://brainsnorkel.github.io/eso-build-o-rama" if r.pg.is_develop else "https://esobuild.com"


def _site_base(r: Rendered) -> str:
    """The update's base URL."""
    return f"{_site_root(r)}/{r.pg.update_prefix}"


def _json_ld(r: Rendered, filename: str) -> List[dict]:
    return [json.loads(t.string) for t in r.soup(filename).find_all("script", type="application/ld+json")]


def _json_strings(value):
    """Every string in decoded JSON, keys included."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _json_strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _json_strings(v)


def _url_problems(r: Rendered) -> List[str]:
    """Each page: one canonical and one og:url, the same, and both the update's
    base + '/' + the page's own file name (so the file exists); one WebSite
    JSON-LD block whose url is the site's root."""
    base, problems = _site_base(r), []
    for name in _all_pages(r):
        soup = r.soup(name)
        canonical = [t.get("href") for t in soup.find_all("link", rel="canonical")]
        og = [t.get("content") for t in soup.find_all("meta", attrs={"property": "og:url"})]
        if len(canonical) != 1 or og != canonical:
            problems.append(f"{name}: canonical {canonical}, og:url {og}")
        elif canonical[0] != f"{base}/{name}":
            problems.append(f"{name}: canonical {canonical[0]!r}, want {base}/{name!r}")
        sites = [d.get("url") for d in _json_ld(r, name) if d.get("@type") == "WebSite"]
        if sites != [f"{_site_root(r)}/"]:
            problems.append(f"{name}: WebSite JSON-LD urls {sites}")
    return problems


def _sitemap_problems(r: Rendered) -> List[str]:
    """robots.txt names the update's sitemap.xml; every sitemap <loc> is a page
    in the render and that page's canonical."""
    base = _site_base(r)
    locs = [loc.text for loc in ET.parse(r.out / "sitemap.xml").getroot().iter(SITEMAP_LOC)]
    problems = [] if locs else ["sitemap.xml lists no URLs"]
    robots = (r.out / "robots.txt").read_text(encoding="utf-8").splitlines()
    if f"Sitemap: {base}/sitemap.xml" not in robots:
        problems.append(f"robots.txt: no 'Sitemap: {base}/sitemap.xml' line")
    for loc in locs:
        name = loc[len(base) + 1:] if loc.startswith(base + "/") else ""
        if not name or not (r.out / name).is_file():
            problems.append(f"sitemap: {loc} names no page in the render")
        elif [t.get("href") for t in r.soup(name).find_all("link", rel="canonical")] != [loc]:
            problems.append(f"sitemap: {loc} is not the canonical of {name}")
    return problems


def test_every_page_has_one_canonical_url_its_own(rendered):
    problems = _url_problems(rendered)
    assert not problems, _report(problems)


def test_sitemap_lists_each_pages_canonical(rendered):
    problems = _sitemap_problems(rendered)
    assert not problems, _report(problems)


def test_json_ld_parses_and_holds_no_html_entities(rendered):
    """Autoescape must not reach JSON-LD: in a script, &#39; is not decoded."""
    problems = []
    for name in _all_pages(rendered):
        for block in rendered.soup(name).find_all("script", type="application/ld+json"):
            try:
                data = json.loads(block.string)
            except ValueError as e:
                problems.append(f"{name}: JSON-LD does not parse: {e}")
                continue
            bad = [s for s in _json_strings(data) if any(e in s for e in LD_ENTITIES)]
            if bad:
                problems.append(f"{name}: HTML entity in JSON-LD: {bad[0][:80]!r}")
    assert not problems, _report(problems)


def test_breadcrumb_lists_link_to_pages_in_the_render(rendered):
    """Home and About have none; every other page has one: positions 1..n, Home
    (this update's index) first, the page itself last, each URL a file in the
    render and each #fragment an id on that page."""
    r, base, problems = rendered, _site_base(rendered), []
    for name in _all_pages(r):
        lists = [d for d in _json_ld(r, name) if d.get("@type") == "BreadcrumbList"]
        if name in ("index.html", "about.html"):
            if lists:
                problems.append(f"{name}: has a BreadcrumbList")
            continue
        if len(lists) != 1:
            problems.append(f"{name}: {len(lists)} BreadcrumbLists")
            continue
        items = lists[0]["itemListElement"]
        if [i["position"] for i in items] != list(range(1, len(items) + 1)):
            problems.append(f"{name}: positions {[i['position'] for i in items]}")
        urls = [i["item"] for i in items]
        if urls[0] != f"{base}/index.html" or urls[-1] != f"{base}/{name}":
            problems.append(f"{name}: crumbs run {urls[0]} .. {urls[-1]}")
        for url in urls:
            page, _, fragment = url.partition("#")
            target = page[len(base) + 1:] if page.startswith(base + "/") else ""
            if not target or not (r.out / target).is_file():
                problems.append(f"{name}: crumb {url} names no page in the render")
            elif fragment and r.soup(target).find(id=fragment) is None:
                problems.append(f"{name}: crumb {url}: no id {fragment!r} on {target}")
    assert not problems, _report(problems)


# page -> its BreadcrumbList URLs, written out by hand. The last is the page's own
# URL: its canonical and og:url. Trial pages keep the apostrophe in their file
# name, build pages drop it, '/' in a boss name becomes '-'.
FIXTURE_URLS = {
    "kyne's-aegis.html": [
        "https://esobuild.com/u51/index.html",
        "https://esobuild.com/u51/kyne's-aegis.html",
    ],
    "kynes-aegis-lord-falgravn-ass-shadow-siphon-perfected-slivers-of-the-null-arca-savage-werewolf.html": [
        "https://esobuild.com/u51/index.html",
        "https://esobuild.com/u51/kyne's-aegis.html",
        "https://esobuild.com/u51/kyne's-aegis.html#lord-falgravn",
        "https://esobuild.com/u51/kynes-aegis-lord-falgravn-ass-shadow-siphon-perfected-slivers-of-the-null-arca-savage-werewolf.html",
    ],
    "maw-of-lorkhaj-zhajhassa-the-forgotten-ardent-draconic-earthen-perfected-lucent-echoes-powerful-assault.html": [
        "https://esobuild.com/u51/index.html",
        "https://esobuild.com/u51/maw-of-lorkhaj.html",
        "https://esobuild.com/u51/maw-of-lorkhaj.html#zhajhassa-the-forgotten",
        "https://esobuild.com/u51/maw-of-lorkhaj-zhajhassa-the-forgotten-ardent-draconic-earthen-perfected-lucent-echoes-powerful-assault.html",
    ],
    "lucent-citadel-zilyesset---count-ryelaz-ardent-draconic-earthen-roar-of-alkosh-zens-redress.html": [
        "https://esobuild.com/u51/index.html",
        "https://esobuild.com/u51/lucent-citadel.html",
        "https://esobuild.com/u51/lucent-citadel.html#zilyesset---count-ryelaz",
        "https://esobuild.com/u51/lucent-citadel-zilyesset---count-ryelaz-ardent-draconic-earthen-roar-of-alkosh-zens-redress.html",
    ],
    "tldr-ardent-draconic-earthen-roar-of-alkosh-zens-redress.html": [
        "https://esobuild.com/u51/index.html",
        "https://esobuild.com/u51/tldr-top-builds.html",
        "https://esobuild.com/u51/tldr-ardent-draconic-earthen-roar-of-alkosh-zens-redress.html",
    ],
    "tldr-top-builds.html": [
        "https://esobuild.com/u51/index.html",
        "https://esobuild.com/u51/tldr-top-builds.html",
    ],
}


@pytest.mark.parametrize("filename", sorted(FIXTURE_URLS))
def test_fixture_page_urls(fixture_render, filename):
    crumbs = FIXTURE_URLS[filename]
    soup = fixture_render.soup(filename)
    assert [t.get("href") for t in soup.find_all("link", rel="canonical")] == [crumbs[-1]]
    assert _meta(soup, "property", "og:url") == crumbs[-1]
    lists = [d for d in _json_ld(fixture_render, filename) if d["@type"] == "BreadcrumbList"]
    assert [i["item"] for i in lists[0]["itemListElement"]] == crumbs


def test_a_dev_render_uses_the_github_io_base(tmp_path):
    """An output path containing 'dev' makes a dev render: its canonicals, og:url,
    breadcrumbs, WebSite JSON-LD, sitemap and robots.txt all use the github.io
    project base."""
    path, update = _dataset("fixture")
    r = _render("dev", path, tmp_path / "output-dev" / update, update, detect_develop=True)
    assert r.pg.is_develop
    assert _site_base(r) == "https://brainsnorkel.github.io/eso-build-o-rama/u51"
    assert _meta(r.soup("about.html"), "property", "og:url") == \
        "https://brainsnorkel.github.io/eso-build-o-rama/u51/about.html"
    problems = _url_problems(r) + _sitemap_problems(r)
    assert not problems, _report(problems)
    crumbs = [d for d in _json_ld(r, "tldr-top-builds.html") if d["@type"] == "BreadcrumbList"]
    assert crumbs[0]["itemListElement"][0]["item"] == "https://brainsnorkel.github.io/eso-build-o-rama/u51/index.html"


def test_a_page_without_page_url_has_no_canonical_or_og_url(tmp_path):
    """No page_url in the context: neither tag, rather than a wrong one."""
    pg = _gen(tmp_path, write_cards=False)
    soup = BeautifulSoup(pg.env.from_string('{% extends "base.html" %}').render(**pg._get_common_context()),
                         "html.parser")
    assert soup.find("link", rel="canonical") is None
    assert soup.find("meta", attrs={"property": "og:url"}) is None
    ld = [json.loads(t.string) for t in soup.find_all("script", type="application/ld+json")]
    assert [(d["@type"], d["url"]) for d in ld] == [("WebSite", "https://esobuild.com/")]


@pytest.mark.parametrize("mundus", ["The Thief", ""])
def test_howto_is_valid_json_without_sets_bars_or_mundus(fixture_render, tmp_path, mundus):
    """No fixture build lacks all of these, so one is stripped. A mundus after an
    empty set list was a ',{' with nothing before it in the hand-built JSON."""
    original = fixture_render.builds[0]
    build = copy.copy(original)
    build.sets = []
    build.best_player = copy.copy(original.best_player)
    build.best_player.mundus = mundus
    build.best_player.abilities_bar1 = []
    build.best_player.abilities_bar2 = []
    page = Path(_gen(tmp_path, write_cards=False).generate_build_page(build, "unknown"))
    blocks = JSON_LD_RE.findall(page.read_text(encoding="utf-8"))
    howto = [d for d in map(json.loads, blocks) if d["@type"] == "HowTo"]
    assert len(howto) == 1
    assert howto[0]["supply"] == ([{"@type": "HowToSupply", "name": f"{mundus} Mundus Stone"}] if mundus else [])
    assert [s["name"] for s in howto[0]["step"]] == ["Equip Gear Sets"]


HOSTILE = "X</script><script>alert(1)</script><!--\"\\\n &'Y"


def test_json_ld_keeps_hostile_names_inside_its_script(fixture_render, tmp_path):
    """Boss, set, mundus and ability names come from ESO Logs. tojson escapes <, >,
    & and ' so a name cannot close the JSON-LD script early; json.dumps|safe would
    let '</script>' through."""
    original = fixture_render.builds[0]
    build = copy.copy(original)
    build.boss_name = f"Boss {HOSTILE}"
    build.sets = [f"Set {HOSTILE}"] + list(original.sets[1:])
    bp = build.best_player = copy.copy(original.best_player)
    bp.mundus = f"Mundus {HOSTILE}"
    bp.abilities_bar1 = [copy.copy(a) for a in original.best_player.abilities_bar1]
    bp.abilities_bar1[0].ability_name = f"Skill {HOSTILE}"
    text = Path(_gen(tmp_path, write_cards=False).generate_build_page(build, "unknown")).read_text(encoding="utf-8")
    assert "<script>alert(1)" not in text
    blocks = JSON_LD_RE.findall(text)
    assert len(blocks) == 3  # WebSite, BreadcrumbList, HowTo
    assert not any("</script" in b.lower() or "<!--" in b for b in blocks)
    decoded = [s for b in blocks for s in _json_strings(json.loads(b))]
    for value in (f"Boss {HOSTILE}", f"Set {HOSTILE} Gear Set", f"Mundus {HOSTILE} Mundus Stone"):
        assert value in decoded
    assert any(f"Skill {HOSTILE}" in s for s in decoded)


# --- tests: the archive URL contract ----------------------------------------
#
# Complete 2-piece sets are display-only (bead eso-build-o-rama-yzl, identity
# guard (b); the other three are in test_game_data.py): no change may move a frozen
# archive's URLs. Each archive's committed sitemap and pages are held against a
# render of its builds.json today, which also runs the Top Builds key on the
# archive's builds (the tldr-* pages).

LOC_RE = re.compile(r"<loc>(.*?)</loc>")
# Per archive: committed and rendered sitemap <loc>s (all, distinct); the rendered
# locs the committed sitemap lacks (none since the archives were re-rendered: u48
# and u49 gained build-finder.html); distinct page names of the stored builds and
# of the tldr-* pages, all committed; committed build and tldr pages the render
# does not produce (the u48 re-render dropped the 149 build and 15 tldr pages of
# earlier renders, which its sitemap omitted). u50's two duplicate locs are the
# shared filenames of bead 58f.
URL_CONTRACT = {
    "u48": dict(committed_locs=(507, 507), rendered_locs=(507, 507), rendered_only=set(),
                build_pages=489, tldr_pages=20, not_rendered=(0, 0)),
    "u49": dict(committed_locs=(523, 523), rendered_locs=(523, 523), rendered_only=set(),
                build_pages=505, tldr_pages=19, not_rendered=(0, 0)),
    "u50": dict(committed_locs=(563, 561), rendered_locs=(563, 561), rendered_only=set(),
                build_pages=543, tldr_pages=19, not_rendered=(0, 0)),
}


def _archived_updates() -> List[str]:
    updates = json.loads((ROOT / "data" / "update_config.json").read_text(encoding="utf-8")).get("updates", {})
    return sorted(info.get("path_prefix") or key for key, info in updates.items() if info.get("status") == "archived")


def _sitemap_locs(path: Path) -> List[str]:
    """Every <loc> of a sitemap, html.unescape'd: committed sitemaps may predate escaping."""
    return [html.unescape(loc) for loc in LOC_RE.findall(path.read_text(encoding="utf-8"))]


def test_every_archived_update_is_held_to_the_url_contract():
    """Every update data/update_config.json marks archived is in ARCHIVES, so it is
    rendered and checked below, and every ARCHIVES entry has a committed sitemap.
    The freeze commit adds the new archive (docs/UPDATE_FLIP.md step 2)."""
    archived = _archived_updates()
    assert archived, "update_config.json marks no update archived"
    assert set(archived) <= set(ARCHIVES), f"archived but not in ARCHIVES: {sorted(set(archived) - set(ARCHIVES))}"
    missing = [prefix for prefix in ARCHIVES if not (ROOT / "output" / prefix / "sitemap.xml").is_file()]
    assert not missing, f"no committed output/<prefix>/sitemap.xml for {missing}"


def test_archive_url_contract(rendered):
    """Every committed sitemap URL is in the render's sitemap, every stored build's
    page and tldr-* page is a committed file, and the counts are pinned.

    Only the ARCHIVES parameters check anything: test_archive_url_contract[fixture]
    returns at once (the fixture has no committed pages), so of its four passes,
    three are contract checks. It shares the `rendered` fixture: a fixture of its own
    over ARCHIVES would render every archive a second time."""
    if rendered.name not in ARCHIVES:
        return
    r, committed_dir, base = rendered, ROOT / "output" / rendered.name, _site_base(rendered)
    committed, rendered_locs = _sitemap_locs(committed_dir / "sitemap.xml"), _sitemap_locs(r.out / "sitemap.xml")
    missing = sorted(set(committed) - set(rendered_locs))
    assert not missing, "committed sitemap URLs the render does not list:\n" + _report(missing)
    committed_files = {p.name for p in committed_dir.glob("*.html")}
    build_pages = {PageGenerator.build_page_filename(b) for b in r.builds}
    not_committed = sorted((build_pages | set(r.tldr_pages)) - committed_files)
    assert not not_committed, "stored builds whose page is not committed:\n" + _report(not_committed)
    committed_tldr = {name for name in committed_files if name.startswith("tldr-")} - NON_BUILD_PAGES
    committed_build = (committed_files - NON_BUILD_PAGES - committed_tldr
                       - {_trial_file(b.trial_name) for b in r.builds})
    rendered_files = {p.name for p in r.out.glob("*.html")}
    measured = dict(
        committed_locs=(len(committed), len(set(committed))),
        rendered_locs=(len(rendered_locs), len(set(rendered_locs))),
        rendered_only={loc[len(base) + 1:] if loc.startswith(base + "/") else loc
                       for loc in set(rendered_locs) - set(committed)},
        build_pages=len(build_pages),
        tldr_pages=len(r.tldr_pages),
        not_rendered=(len(committed_build - rendered_files), len(committed_tldr - rendered_files)),
    )
    assert r.name in URL_CONTRACT, f"no URL-contract pins for {r.name} (docs/UPDATE_FLIP.md step 2); measured {measured}"
    assert measured == URL_CONTRACT[r.name]
