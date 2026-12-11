"""The flip-PR tripwire: would the committed output/ still fit on GitHub Pages?

predeploy_guard.py refuses a deploy whose artifact tar is over 10^9 bytes, but
it only sees the tree on deploy day. An update flip commits a whole archive
(about 150 MB), so this test projects the published size of the committed tree
and fails the pull request that would take the site over the limit, before
any deploy does.

The projection is the committed output/ measured as upload-pages-artifact
tars it (predeploy_guard.published_size), after the workflow's publish
transforms (publish_transforms: every builds.json counted at its minified size,
computed in memory from the same code the workflow step runs, so committed
pretty JSON is not counted at its pretty size), plus an allowance for what CI
adds on top: the current update, which is generated on every run and never
committed, and the root 404 page.

The current-update allowance is the larger of:
- the largest committed archive after the transforms (the next update is
  expected to be about the size of the last one), and
- CURRENT_UPDATE_SIZE: u51 as deployed by run 48704922809 on 2026-12-11,
  with its builds.json minified and its static/ pruned (measured from the
  run's artifact tar; on 2026-12-10, before the prune, it was 156,197,376).
It assumes no growth between updates (u51 was 13% larger than u50 as
published), so the warning line, reported here as a pytest warning, is the time
to plan the next cut (see "Published size" in scripts/README.md).
"""
import functools
import json
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import predeploy_guard  # noqa: E402
import publish_transforms  # noqa: E402

OUTPUT = ROOT / "output"
CURRENT_UPDATE_SIZE = 139_304_960   # u51 tar bytes after minify and static prune, 2026-12-11 (see above)
ROOT_PAGES_SIZE = 1_000_000         # 404.html (72 KB today) and the regenerated root pages, rounded up


@functools.lru_cache(maxsize=None)
def committed():
    """(size as committed, size after the publish transforms, the transform sizes)."""
    sizes = publish_transforms.minified_sizes(OUTPUT)
    return predeploy_guard.published_size(OUTPUT), predeploy_guard.published_size(OUTPUT, sizes), sizes


def config() -> dict:
    return json.loads((ROOT / "data" / "update_config.json").read_text(encoding="utf-8"))


def projection() -> tuple:
    """(projected tar bytes, how it was made up)."""
    cfg = config()
    _, published, _ = committed()
    archived = {predeploy_guard.update_prefix(cfg, key) for key, info in cfg.get("updates", {}).items()
                if info.get("status") == "archived"}
    archives = {prefix: published.by_top[prefix] for prefix in archived if prefix in published.by_top}
    current = predeploy_guard.update_prefix(cfg, cfg["current_update"])
    committed_current = published.by_top.get(current, 0)   # CI regenerates it; normally not committed
    allowance = max([CURRENT_UPDATE_SIZE, committed_current, *archives.values()])
    total = published.tar_bytes - committed_current + allowance + ROOT_PAGES_SIZE
    parts = (f"committed output/ after publish transforms {published.tar_bytes:,} B; archives "
             f"{ {k: f'{v:,}' for k, v in sorted(archives.items())} }; current update {current} allowance "
             f"{allowance:,} B; root pages {ROOT_PAGES_SIZE:,} B")
    return total, parts


def test_the_committed_tree_plus_a_current_update_fits_on_github_pages():
    total, parts = projection()
    assert committed()[1].problems == []
    assert total <= predeploy_guard.SIZE_LIMIT, (
        f"projected published size {total / 1e6:,.1f} MB is over the {predeploy_guard.SIZE_LIMIT / 1e6:,.0f} MB "
        f"limit the deploy guard enforces ({parts}). Publish less before merging: see \"Published size\" in "
        f"scripts/README.md")
    if total >= predeploy_guard.SIZE_WARN:
        warnings.warn(f"projected published size {total / 1e6:,.1f} MB is at or over the "
                      f"{predeploy_guard.SIZE_WARN / 1e6:,.0f} MB warning line ({parts})")


def test_the_projection_counts_builds_json_at_its_published_size():
    """Every committed builds.json is counted as the workflow publishes it:
    minified, never at its committed pretty size."""
    raw, published, sizes = committed()
    on_disk = {rel: (OUTPUT / rel).stat().st_size for rel in sizes}
    assert set(sizes) == {p.relative_to(OUTPUT).as_posix() for p in OUTPUT.glob("*/builds.json")}
    assert sizes, "no builds.json committed under output/: update this test"
    for rel, size in sizes.items():
        assert size < on_disk[rel], f"{rel} is committed compact: the projection cannot tell the transform ran"
    assert raw.file_bytes - published.file_bytes == sum(on_disk.values()) - sum(sizes.values())
    assert published.files == raw.files
