#!/usr/bin/env python3
"""Pre-deploy guard: refuse to publish an output/ tree that would break the site.

The workflow runs this right before 'Setup Pages', on the exact tree it is about
to upload. It uses the standard library only, so it also runs in deploy_only
mode, which skips the Python setup step.

Fails (exit 1) when:
- the root index.html does not redirect to the active update's index.html
  (active_update in data/update_config.json), or that page is missing. When
  root-page generation fails (main.py only logs it), the committed
  output/index.html stays in place, and it may redirect elsewhere.
- the update this run generated (--current-prefix) has no index.html, no
  sitemap.xml, or no readable builds.json with at least one trial.
- a URL in that update's sitemap has no file, meaning a page failed to render.

Warns (a GitHub annotation, exit 0) when that update's pages lack a social card
file. Cards are cosmetic, and failing on them would hold back every hourly update.
Also warns when output/404.html is missing: main.py writes it and it is never
committed, so a deploy_only run publishes without it and missing pages get
GitHub's default 404 until the next scan run deploys.

usage: predeploy_guard.py OUTPUT_DIR [--config data/update_config.json] [--current-prefix u51]
"""
import argparse
import html
import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

REFRESH = re.compile(r'<meta\s+http-equiv="refresh"\s+content="[^"]*?url=([^"]+)"', re.I)
REPLACE = re.compile(r'location\.replace\(\s*"([^"]+)"\s*\)')
LOC = re.compile(r"<loc>\s*([^<]+?)\s*</loc>")
OG_IMAGE = re.compile(r'<meta\s+property="og:image"\s+content="([^"]*)"')


class Guard:
    def __init__(self):
        self.errors, self.warnings = [], []

    def fail(self, message):
        self.errors.append(message)
        print(f"::error title=Pre-deploy guard::{message}")

    def warn(self, message):
        self.warnings.append(message)
        print(f"::warning title=Pre-deploy guard::{message}")

    def ok(self, message):
        print(f"OK   {message}")


def update_prefix(config: dict, key: str) -> str:
    return (config.get("updates", {}).get(key, {}) or {}).get("path_prefix") or key


def check_root_redirect(g: Guard, out: Path, config: dict) -> None:
    active = config.get("active_update")
    if not active:
        g.fail("update_config.json has no active_update")
        return
    want = f"{update_prefix(config, active)}/index.html"
    root = out / "index.html"
    if not root.is_file():
        g.fail("output/index.html is missing")
        return
    text = root.read_text(encoding="utf-8", errors="replace")
    targets = REFRESH.findall(text) + REPLACE.findall(text)
    if not targets:
        g.fail("output/index.html has no redirect (meta refresh or location.replace)")
    elif any(t != want for t in targets):
        g.fail(f"output/index.html redirects to {sorted(set(targets))}, not the active update's {want} "
               f"(root pages were not regenerated?)")
    else:
        g.ok(f"root redirect -> {want}")
    if not (out / want).is_file():
        g.fail(f"the active update's page output/{want} is missing")
    else:
        g.ok(f"output/{want} exists")


def check_not_found_page(g: Guard, out: Path) -> None:
    if (out / "404.html").is_file():
        g.ok("output/404.html exists")
    else:
        g.warn("output/404.html is missing (never committed; deploy_only runs lack it): missing pages "
               "get GitHub's default 404 until the next scan run deploys")


def update_file(update: Path, prefix: str, url: str):
    """The file in the update directory that a URL under /<prefix>/ names, or None
    for a URL outside the update. Matching on the /<prefix>/ segment keeps the
    site's base URL out of it (dev sitemaps use a github.io project path)."""
    path = unquote(urlparse(html.unescape(url)).path)
    marker = f"/{prefix}/"
    if marker not in path:
        return None
    rest = path.split(marker, 1)[1]
    if not rest or rest.endswith("/"):
        rest += "index.html"
    return update / rest


def check_current_update(g: Guard, out: Path, prefix: str) -> None:
    update = out / prefix
    for name in ("index.html", "sitemap.xml"):
        if (update / name).is_file():
            g.ok(f"{prefix}/{name} exists")
        else:
            g.fail(f"{prefix}/{name} is missing")
    try:
        trials = json.loads((update / "builds.json").read_text(encoding="utf-8")).get("trials") or {}
    except (OSError, ValueError, AttributeError) as e:
        g.fail(f"{prefix}/builds.json is missing or unreadable: {e}")
    else:
        if trials:
            g.ok(f"{prefix}/builds.json has {len(trials)} trials")
        else:
            g.fail(f"{prefix}/builds.json has no trials")

    sitemap = update / "sitemap.xml"
    if sitemap.is_file():
        urls = [u for u in LOC.findall(sitemap.read_text(encoding="utf-8", errors="replace"))]
        def present(url):
            page = update_file(update, prefix, url)
            return page is not None and page.is_file()

        missing = [u for u in urls if not present(u)]
        if not urls:
            g.fail(f"{prefix}/sitemap.xml lists no URLs")
        elif missing:
            g.fail(f"{len(missing)} of {len(urls)} URLs in {prefix}/sitemap.xml have no file in {prefix}/ "
                   f"(pages that failed to render?), e.g. {missing[:3]}")
        else:
            g.ok(f"all {len(urls)} URLs in {prefix}/sitemap.xml have a file")

    pages = sorted(update.glob("*.html"))
    def has_card(page):
        for url in OG_IMAGE.findall(page.read_text(encoding="utf-8", errors="replace")):
            card = update_file(update, prefix, url)
            if card is not None and card.parent == update / "cards" and card.is_file():
                return True
        return False

    no_card = [p.name for p in pages if not has_card(p)]
    if no_card:
        g.warn(f"{len(no_card)} of {len(pages)} pages in {prefix}/ have no social card file, "
               f"e.g. {no_card[:3]}")
    elif pages:
        g.ok(f"all {len(pages)} pages in {prefix}/ have a social card file")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("output_dir")
    parser.add_argument("--config", default=str(Path(__file__).resolve().parent.parent / "data" / "update_config.json"))
    parser.add_argument("--current-prefix", default="",
                        help="path prefix of the update this run generated; empty in deploy_only mode")
    args = parser.parse_args(argv)

    out = Path(args.output_dir)
    g = Guard()
    try:
        config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        g.fail(f"cannot read {args.config}: {e}")
        config = None
    if config is not None:
        check_root_redirect(g, out, config)
    check_not_found_page(g, out)
    if args.current_prefix:
        check_current_update(g, out, args.current_prefix)

    print(f"\nPre-deploy guard: {len(g.errors)} error(s), {len(g.warnings)} warning(s)")
    return 1 if g.errors else 0


if __name__ == "__main__":
    sys.exit(main())
