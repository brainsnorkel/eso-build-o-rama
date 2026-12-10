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
- the tar that upload-pages-artifact builds from the tree is over SIZE_LIMIT
  bytes (GitHub Pages: "Published GitHub Pages sites may be no larger than
  1 GB"), or a symlink in the tree cannot be followed. Runs in both modes.

Warns (a GitHub annotation, exit 0) when that update's pages lack a social card
file. Cards are cosmetic, and failing on them would hold back every hourly update.
Also warns when output/404.html is missing: main.py writes it and it is never
committed, so a deploy_only run publishes without it and missing pages get
GitHub's default 404 until the next scan run deploys. Also warns when the
published tar reaches SIZE_WARN bytes, and when the tree holds symlinks (the
artifact stores a full copy of their targets, so they save nothing).

usage: predeploy_guard.py OUTPUT_DIR [--config data/update_config.json] [--current-prefix u51]
"""
import argparse
import html
import json
import os
import re
import stat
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


# --- Published size ------------------------------------------------------------
# actions/upload-pages-artifact@v5 (its action.yml, the Linux "Archive artifact"
# step) builds the Pages artifact with
#   tar --dereference --hard-dereference --directory "$INPUT_PATH" \
#       -cvf "$RUNNER_TEMP/artifact.tar" --exclude=.git --exclude=.github \
#       --exclude=.[^/]* .
# (the last exclude because include-hidden-files defaults to false), and GNU tar
# on the ubuntu runner writes its default 'gnu' format, blocking factor 20. So:
# - the members are ./ and then ./<path> for each file and ./<path>/ for each
#   directory;
# - a symlink is stored as a copy of its target (a linked directory is walked),
#   and a hard link as a full copy (--hard-dereference), so links save nothing;
# - a path component that starts with a dot is left out with everything under it;
# - each member is a 512-byte header plus its data padded to 512-byte blocks; a
#   name over 100 bytes is preceded by a GNU ././@LongLink member (a header, then
#   the name and a NUL padded to 512);
# - the archive ends with two zero blocks, padded to a whole 10,240-byte record.
# This matched the artifact.tar of deploy run 48637587688 to the byte
# (680,263,680 bytes; 101 names of exactly 100 bytes and 97 of exactly 101).
TAR_BLOCK = 512
TAR_RECORD = 20 * TAR_BLOCK
TAR_NAME_FIELD = 100
# GitHub's limits page: "Published GitHub Pages sites may be no larger than 1 GB."
# It does not say whether that is 10^9 bytes or 1 GiB, or files or the tar;
# 10^9 tar bytes is the strictest reading (the tar is a little larger than the
# files). The warning line leaves room for one update flip to be planned.
SIZE_WARN = 850_000_000
SIZE_LIMIT = 1_000_000_000
SIZE_DOCS = '"Published size" in scripts/README.md'


def _tar_padded(size: int) -> int:
    return -(-size // TAR_BLOCK) * TAR_BLOCK


def tar_member_bytes(name: str, size: int) -> int:
    """The bytes one member adds to the artifact tar: its header (plus a GNU
    LongLink member for a name over 100 bytes) and its data padded to blocks."""
    length = len(os.fsencode(name))
    long_name = TAR_BLOCK + _tar_padded(length + 1) if length > TAR_NAME_FIELD else 0
    return long_name + TAR_BLOCK + _tar_padded(size)


class PublishedSize:
    """The artifact tar of a tree: tar_bytes in all, file_bytes of data in
    `files` files, by_top (tar bytes per top-level directory; files at the root
    under "(root files)"), the symlinks followed and the problems (paths tar
    could not archive)."""

    def __init__(self):
        self.tar_bytes = self.file_bytes = self.files = 0
        self.by_top, self.symlinks, self.problems = {}, [], []


def published_size(out: Path, size_overrides: dict = None) -> PublishedSize:
    """The size of the tar upload-pages-artifact builds from out (see above).
    size_overrides maps a file's path relative to out ('u48/builds.json') to the
    size to count for it, as for a file a publish transform would rewrite."""
    out = Path(out)
    overrides = size_overrides or {}
    result = PublishedSize()
    result.tar_bytes = tar_member_bytes("./", 0)

    def add(top: str, name: str, size: int) -> None:
        member = tar_member_bytes(name, size)
        result.tar_bytes += member
        result.by_top[top] = result.by_top.get(top, 0) + member

    def walk(path: str, rel: str, ancestors: dict) -> None:
        try:
            entries = sorted(os.scandir(path), key=lambda e: e.name)
        except OSError as e:
            result.problems.append(f"output/{rel}: cannot list it ({e.strerror or e})")
            return
        for entry in entries:
            if entry.name.startswith("."):
                continue   # .git, .github and every other dot-name, at any depth
            path_rel = f"{rel}{entry.name}"
            top = path_rel.split("/", 1)[0] if rel else None
            if entry.is_symlink():
                result.symlinks.append(path_rel)
            try:
                st = os.stat(entry.path)   # follows symlinks, as --dereference does
            except OSError as e:
                result.problems.append(f"output/{path_rel}: {e.strerror or e} "
                                       f"(a broken symlink? tar follows every symlink)")
                continue
            if stat.S_ISDIR(st.st_mode):
                key = (st.st_dev, st.st_ino)
                if key in ancestors:
                    result.problems.append(f"output/{path_rel}: a symlink loop (it leads back to "
                                           f"output/{ancestors[key]}, and tar follows every symlink)")
                    continue
                add(top or entry.name, f"./{path_rel}/", 0)
                walk(entry.path, f"{path_rel}/", {**ancestors, key: path_rel})
            elif stat.S_ISREG(st.st_mode):
                size = overrides.get(path_rel, st.st_size)
                add(top or "(root files)", f"./{path_rel}", size)
                result.file_bytes += size
                result.files += 1
            elif not stat.S_ISSOCK(st.st_mode):   # tar skips sockets; a fifo or device is a bare header
                add(top or "(root files)", f"./{path_rel}", 0)

    try:
        root = os.stat(out)
    except OSError as e:
        result.problems.append(f"{out}: {e.strerror or e}")   # the root checks name this too
        return result
    walk(str(out), "", {(root.st_dev, root.st_ino): ""})
    result.tar_bytes = -(-(result.tar_bytes + 2 * TAR_BLOCK) // TAR_RECORD) * TAR_RECORD
    return result


def _mb(size: int) -> str:
    return f"{size / 1e6:,.1f} MB"


def check_published_size(g: Guard, out: Path) -> None:
    size = published_size(out)
    for problem in size.problems:
        g.fail(f"{problem}: upload-pages-artifact cannot archive it")
    if size.symlinks:
        g.warn(f"{len(size.symlinks)} symlink(s) in output/ are published as full copies of their targets "
               f"(upload-pages-artifact tars with --dereference), so they save no space, e.g. {size.symlinks[:3]}")
    summary = (f"{_mb(size.tar_bytes)} ({size.tar_bytes / 2**20:,.1f} MiB, {size.tar_bytes:,} bytes, "
               f"{size.files:,} files)")
    largest = ", ".join(f"{name} {_mb(b)}" for name, b in
                        sorted(size.by_top.items(), key=lambda item: (-item[1], item[0]))[:5])
    if size.tar_bytes > SIZE_LIMIT:
        g.fail(f"output/ publishes {summary} as upload-pages-artifact tars it, over the {_mb(SIZE_LIMIT)} limit "
               f"(GitHub Pages: sites may be no larger than 1 GB). Deploy refused; the live site stays as it was. "
               f"Largest: {largest}. Publish less before deploying: see {SIZE_DOCS}")
    elif size.tar_bytes >= SIZE_WARN:
        g.warn(f"output/ publishes {summary} as upload-pages-artifact tars it, at or over the {_mb(SIZE_WARN)} "
               f"warning line; deploys fail above {_mb(SIZE_LIMIT)}. Largest: {largest}. "
               f"Cut what is published before the next update flip: see {SIZE_DOCS}")
    else:
        g.ok(f"output/ publishes {summary} as upload-pages-artifact tars it "
             f"(warning at {_mb(SIZE_WARN)}, limit {_mb(SIZE_LIMIT)})")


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
    check_published_size(g, out)
    if args.current_prefix:
        check_current_update(g, out, args.current_prefix)

    print(f"\nPre-deploy guard: {len(g.errors)} error(s), {len(g.warnings)} warning(s)")
    return 1 if g.errors else 0


if __name__ == "__main__":
    sys.exit(main())
