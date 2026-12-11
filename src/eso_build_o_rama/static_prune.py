"""Publish only the static files an update uses.

PageGenerator copies the repo static/ except social-backgrounds/ (about 1,900
files) into <output root>/<prefix>/static/ on every render, but an update's pages load only
a few hundred of them. prune_update_static deletes the rest. It keeps the union of:

- every file a page of the update references (src, href, srcset, CSS url(),
  og:image and twitter:image), each resolved against that page's own URL as a
  browser resolves it, and
- static/icons/<stem>.png for every ability_icon in the update's builds.json
  (the rule of scripts/deployment_check.py check 5, which uses the same walk).

The keep set comes from the files on disk, so it holds for whatever is
published: pages left from an earlier render keep their files too.

main.py prunes the update after every render and scripts/regenerate_archive.py
after every archive re-render. Run on its own, it is a dry run unless --apply:

    python3 -m src.eso_build_o_rama.static_prune PREFIX [--output-root DIR] [--apply]

from the repo root. It prints the files it would delete (or deleted), one per
line, and exits 0; 2 when it refuses (nothing deleted, the reason logged).

Standard library only, and nothing from this package: scripts and tests import
it, and its CLI must never construct a PageGenerator (whose __init__ re-copies
static/).
"""

import argparse
import html
import json
import logging
import os
import posixpath
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import quote, unquote, urljoin, urlsplit

logger = logging.getLogger(__name__)

STATIC_DIR = "static"
_BASE = "https://esobuild.com"   # only a base for urljoin: matching ignores the host

REFERENCE = re.compile(r"""\b(?:src|href)\s*=\s*["']([^"']*)["']""", re.I)
SRCSET = re.compile(r"""\bsrcset\s*=\s*["']([^"']*)["']""", re.I)
CSS_URL = re.compile(r"""url\(\s*["']?([^"')]*)["']?\s*\)""", re.I)
META_IMAGE = re.compile(r"""<meta\b[^>]*\b(?:property|name)\s*=\s*["'](?:og:image|twitter:image)["'][^>]*>""", re.I)
CONTENT = re.compile(r"""\bcontent\s*=\s*["']([^"']*)["']""", re.I)


def _css_url(value: str) -> str:
    """A url() value entity-decoded, without the quotes an attribute had to
    escape: style="background:url(&quot;static/x.png&quot;)" loads static/x.png."""
    value = html.unescape(value).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    return value


def page_references(text: str) -> list:
    """Every URL in a page's markup that a browser or crawler fetches or
    follows: src, href, srcset candidates, CSS url(), and the og:image and
    twitter:image meta tags, entity-decoded (sanity&#x27;s-edge-... is a file
    name, not a fragment). URLs a script builds are not seen; no update page
    builds one (only the root 404 page does)."""
    refs = [html.unescape(ref).strip() for ref in REFERENCE.findall(text)]
    refs += [_css_url(ref) for ref in CSS_URL.findall(text)]
    if "srcset" in text.lower():   # no page has one today; the scan alone costs ~1 s per update
        refs += [html.unescape(candidate.split()[0]).strip() for value in SRCSET.findall(text)
                 for candidate in value.split(",") if candidate.strip()]
    refs += [html.unescape(m.group(1)).strip()
             for tag in META_IMAGE.findall(text) for m in [CONTENT.search(tag)] if m]
    return refs


def builds_json_icon_stems(data) -> dict:
    """{ability_icon stem: ability name} for every build in a builds.json value:
    every dict with both best_player and build_slug, over all_players plus
    best_player, both bars. The rule of deployment_check check 5."""
    referenced = {}

    def walk(obj):
        if isinstance(obj, dict):
            if "best_player" in obj and "build_slug" in obj:
                for player in (obj.get("all_players") or []) + [obj.get("best_player")]:
                    for bar in ("abilities_bar1", "abilities_bar2"):
                        for ab in (player or {}).get(bar) or []:
                            stem = ab.get("ability_icon")
                            if stem:
                                referenced.setdefault(stem, ab.get("ability_name") or "?")
                return
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)

    walk(data)
    return referenced


def static_file(ref: str, page_path: str, prefix: str) -> Optional[str]:
    """The path under <prefix>/static/ that ref, on the page served at
    /<page_path>, loads; None if it loads nothing there. Resolved as a browser
    resolves it (backslashes as slashes, %-escaped dot segments collapsed),
    then matched on the /<prefix>/static/ path segment, so the site's host does
    not matter (development renders use a github.io base)."""
    url = urljoin(f"{_BASE}/{quote(page_path)}", ref.replace("\\", "/"))
    raw = unquote(urlsplit(url).path)
    if raw.endswith("/"):
        return None   # a directory, not a file
    path = posixpath.normpath(raw)
    marker = f"/{prefix}/{STATIC_DIR}/"
    if marker not in path:
        return None
    rest = path.split(marker, 1)[1]
    return None if not rest or rest in (".", "..") or rest.startswith("../") else rest


@dataclass(frozen=True)
class StaticPrune:
    removed: tuple = ()     # paths under static/ deleted (a dry run: to delete), sorted
    removed_bytes: int = 0
    kept: int = 0           # files left in static/
    missing: tuple = ()     # used but not in static/: already broken, never the prune's doing
    skipped: str = ""       # set when nothing was deleted: why


def _plan(update: Path, prefix: str):
    """(keep set, {static file: size}) or the reason not to prune. Reads only."""
    if not prefix or prefix in (".", "..") or "/" in prefix or os.sep in prefix or update.name != prefix:
        return f"{update} is not the directory of update {prefix!r}"
    static = update / STATIC_DIR
    for path in (update.parent, update, static):   # not above the output root: /tmp is a symlink on macOS
        if path.is_symlink():
            return f"{path} is a symlink"
    if not static.is_dir():
        return f"{static} is not a directory"
    try:
        icons = builds_json_icon_stems(json.loads((update / "builds.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, AttributeError, TypeError) as e:
        return f"builds.json is missing or unreadable ({e})"
    files, used, pages, errors = {}, set(), 0, []
    for dirpath, dirnames, filenames in os.walk(update, onerror=errors.append):
        rel_dir = Path(dirpath).relative_to(update).as_posix()
        in_static = rel_dir == STATIC_DIR or rel_dir.startswith(STATIC_DIR + "/")
        for name in dirnames:
            if os.path.islink(os.path.join(dirpath, name)):
                return f"{os.path.join(dirpath, name)} is a symlinked directory"
        for name in filenames:
            full = os.path.join(dirpath, name)
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            if in_static:
                st = os.lstat(full)
                if not stat.S_ISREG(st.st_mode):
                    return f"{full} is not a regular file"
                files[rel[len(STATIC_DIR) + 1:]] = st.st_size
            elif name.endswith(".html"):   # a symlinked page is read at its own URL
                try:
                    st = os.stat(full)
                except OSError as e:
                    if os.path.islink(full) and not os.path.exists(full):
                        continue   # a dangling link publishes nothing
                    return f"cannot read {full} ({e})"   # e.g. a directory that can be listed but not entered
                if not stat.S_ISREG(st.st_mode):
                    continue
                try:
                    text = Path(full).read_text(encoding="utf-8", errors="replace")
                except OSError as e:
                    return f"cannot read {full} ({e})"
                pages += 1
                for ref in page_references(text):
                    path = static_file(ref, f"{prefix}/{rel}", prefix)
                    if path:
                        used.add(path)
    if errors:   # a directory that cannot be listed may hold pages
        return f"cannot list {errors[0].filename} ({errors[0]})"
    if not pages:
        return "no pages"
    if not used:
        return f"no page references {STATIC_DIR}/"   # every page's header loads a banner
    return used | {f"icons/{stem}.png" for stem in icons}, files


def prune_update_static(update_dir, prefix: str, dry_run: bool = False) -> StaticPrune:
    """Delete the files in <update_dir>/static/ that no page of the update and
    no builds.json ability_icon uses (see the module docstring); a dry run only
    lists them. Refuses, deleting nothing, when update_dir is not named prefix;
    the output root, update_dir or static/ is a symlink; static/ is missing or
    holds a symlink or a non-regular file; update_dir holds a symlinked
    directory, a directory that cannot be listed or a page that cannot be read;
    builds.json is missing or does not parse; or there is no page or no page
    references static/. Empty directories under static/ go too. Logs what it
    did; a refusal is a warning, never an error."""
    update = Path(os.path.abspath(update_dir))
    static = update / STATIC_DIR
    plan = _plan(update, prefix)
    if isinstance(plan, str):
        logger.warning(f"Not pruning {static}: {plan}")
        return StaticPrune(skipped=plan)
    keep, files = plan
    removed = sorted(set(files) - keep)
    missing = tuple(sorted(keep - set(files)))
    if missing:
        logger.warning(f"{len(missing)} files the pages or builds.json use are not in {static}, e.g. {list(missing[:5])}")
    if not dry_run:
        # Every target must resolve inside <real output root>/<prefix>/static/: a
        # symlinked update dir or static/ resolves elsewhere and stops the prune
        # before the first deletion (_plan refuses those already).
        anchor = os.path.join(os.path.realpath(update.parent), prefix, STATIC_DIR) + os.sep
        targets = [os.path.join(static, *rel.split("/")) for rel in removed]
        for target in targets:
            if not os.path.realpath(target).startswith(anchor):
                raise RuntimeError(f"{target} resolves outside {anchor}")
        for target in targets:
            if stat.S_ISREG(os.lstat(target).st_mode):
                os.unlink(target)
        for dirpath, _dirnames, _filenames in os.walk(static, topdown=False):
            if dirpath != str(static):
                try:
                    os.rmdir(dirpath)   # only succeeds when empty
                except OSError:
                    pass
    removed_bytes = sum(files[rel] for rel in removed)
    logger.info(f"{'Would prune' if dry_run else 'Pruned'} {len(removed)} unused static files "
                f"({removed_bytes / 1e6:.1f} MB) from {static}; {len(files) - len(removed)} kept")
    return StaticPrune(tuple(removed), removed_bytes, len(files) - len(removed), missing)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="List (or with --apply delete) the files in an "
                                     "update's static/ that its pages and builds.json do not use.")
    parser.add_argument("prefix", help="the update's path prefix, e.g. u50")
    parser.add_argument("--output-root", default="output",
                        help="directory holding <prefix>/ (default: output/ in the current directory, "
                             "the repo root)")
    parser.add_argument("--apply", action="store_true", help="delete them (default: a dry run)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    result = prune_update_static(Path(args.output_root) / args.prefix, args.prefix, dry_run=not args.apply)
    for rel in result.removed:
        print(f"{args.prefix}/{STATIC_DIR}/{rel}")
    return 2 if result.skipped else 0


if __name__ == "__main__":
    sys.exit(main())
