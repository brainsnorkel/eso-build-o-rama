"""src/eso_build_o_rama/static_prune.py: each update publishes only the static
files its pages and its builds.json use.

- static_file resolves a reference as a browser does, against the page's own
  URL (pages in a subdirectory, ./, ../, query strings, fragments, %-escapes,
  absolute and protocol-relative URLs, the github.io development base), and
  only within the update's own static/.
- page_references sees every reference form the templates emit, including a
  CSS url() whose quotes an attribute had to escape.
- On a tmp tree: a dry run deletes nothing; a real run deletes exactly the
  files no page and no builds.json ability_icon (best_player and all_players)
  uses, and the directories that leaves empty, and nothing outside static/; a
  second run deletes nothing.
- Every refusal (symlinked output root, update dir or static/, a symlink or
  symlinked directory inside, a directory whose pages cannot be listed or
  read, a prefix that
  is not the directory's name, an empty prefix, missing or corrupt builds.json,
  no pages, no page referencing static/, no static/) deletes nothing anywhere.
  If a refusal ever regressed, the deletion step itself still refuses a target
  that resolves outside <real output root>/<prefix>/static/.
- main.py: the u51 fixture through _regenerate_from_saved_builds with static/
  symlinked to the repo's static/ (as the offline test generators do) leaves
  the repo's static/ untouched; with a real copy, what is left is exactly an
  independent oracle (a raw substring scan of the pages plus every
  "ability_icon" in builds.json), deployment_check check 5 passes and the root
  pages reference no static file. Both main.py paths prune after the card
  prune, and a failing prune never fails the run.
- The CLI is a dry run by default, exits 2 on a refusal and imports nothing
  but the module (no jinja2, no PIL, no PageGenerator).
- The committed archives: a dry run is not refused, finds nothing missing and
  keeps exactly the oracle (counts are not pinned: the archive prune changes them).
"""
import ast
import asyncio
import json
import logging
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

from deployment_check import DeploymentChecker  # noqa: E402
from src.eso_build_o_rama import static_prune  # noqa: E402
from src.eso_build_o_rama.data_store import DataStore  # noqa: E402
from src.eso_build_o_rama.page_generator import PageGenerator  # noqa: E402
from src.eso_build_o_rama.static_prune import page_references, prune_update_static, static_file  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "u51_sample_builds.json"
RAW_STATIC = re.compile(r"""static/([^"'\s)&]+)""")
RAW_ICON = re.compile(r'"ability_icon":\s*"([^"]+)"')


def _listing(directory: Path) -> dict:
    """{path: (mode, size, mtime_ns, link target)} for everything under directory, links not followed."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(directory):
        for name in dirnames + filenames:
            p = os.path.join(dirpath, name)
            st = os.lstat(p)
            out[os.path.relpath(p, directory)] = (st.st_mode, st.st_size, st.st_mtime_ns,
                                                  os.readlink(p) if os.path.islink(p) else None)
    return out


@pytest.fixture
def out_root(tmp_path):
    """An output root whose path has no "dev" in it (PageGenerator would render
    in development mode), removed afterwards."""
    base, made = tmp_path, None
    if "dev" in str(base).lower():
        base = made = Path(tempfile.mkdtemp(prefix="prune-", dir="/tmp"))
    yield base / "output"
    if made:
        shutil.rmtree(made, ignore_errors=True)


class _OfflinePageGenerator(PageGenerator):
    """Links the repo's static/ instead of copying it, as the offline test generators do."""

    def _copy_static_assets(self):
        target = self.output_dir / "static"
        if not target.exists():
            target.symlink_to(ROOT / "static", target_is_directory=True)


def _app(update: Path, generator=PageGenerator):
    from src.eso_build_o_rama.main import ESOBuildORM
    app = ESOBuildORM.__new__(ESOBuildORM)
    app.update_version = "u51"
    app.page_generator = generator(template_dir=str(ROOT / "templates"), output_dir=str(update),
                                   update_prefix="u51", update_label="Update 51", write_cards=False)
    app.data_store = DataStore(builds_file=str(update / "builds.json"))
    return app


@pytest.mark.parametrize("page, ref, want", [
    ("u51/index.html", "static/icons/a.png", "icons/a.png"),
    ("u51/trials/x.html", "../static/icons/a.png", "icons/a.png"),
    ("u51/trials/x.html", "static/icons/a.png", None),
    ("u51/a.html", "./static/x.png?v=2#f", "x.png"),
    ("u51/a.html", "https://esobuild.com/u51/static/icons/a%20b.png", "icons/a b.png"),
    ("u51/a.html", "https://brainsnorkel.github.io/eso-build-o-rama/u51/static/icons/a.png", "icons/a.png"),
    ("u51/a.html", "//esobuild.com/u51/static/a.png", "a.png"),
    ("u51/a.html", "../u50/static/icons/a.png", None),
    ("u51/a.html", "../static/icons/a.png", None),
    ("u51/a.html", "/static/icons/a.png", None),
    ("u51/a.html", "static/icons/../banners/b.png", "banners/b.png"),
    ("u51/a.html", "static/%2E%2E/%2E%2E/x", None),
    ("u51/a.html", "static/..", None),
    ("u51/a.html", "static/..dots.png", "..dots.png"),
    ("u51/a.html", "static/", None),
    ("u51/a.html", "static/icons/", None),
    ("u51/a.html", "x/%2E%2E/static/icons/a.png", "icons/a.png"),
    ("u51/a.html", "static\\icons\\a.png", "icons/a.png"),
    ("u51/a.html", "mailto:a@b.c", None),
    ("u51/sanity's-edge.html", "static/icons/a.png", "icons/a.png"),
])
def test_static_file(page, ref, want):
    assert static_file(ref, page, "u51") == want


@pytest.mark.parametrize("markup, want", [
    ('<img src="static/icons/a.png">', "static/icons/a.png"),
    ("<a href='sanity&#x27;s-edge.html'>", "sanity's-edge.html"),
    ("<style>.h{background:url('static/b.png')}</style>", "static/b.png"),
    ('<div style="--art: url(&quot;static/q.png&quot;)">', "static/q.png"),
    ('<div style="background:url(&#39;static/s.png&#39;)">', "static/s.png"),
    ('<div style="background: url( static/u.png )">', "static/u.png"),
    ('<img srcset="static/1.png 1x, static/2.png 2x">', "static/2.png"),
    ('<meta property="og:image" content="https://esobuild.com/u51/cards/c.png">',
     "https://esobuild.com/u51/cards/c.png"),
    ('<meta content="cards/t.png" name="twitter:image">', "cards/t.png"),
])
def test_page_references(markup, want):
    assert want in page_references(markup)


def test_symlinked_static_through_main_leaves_repo_static_alone(out_root, caplog):
    update = out_root / "u51"
    update.mkdir(parents=True)
    shutil.copy2(FIXTURE, update / "builds.json")
    before = _listing(ROOT / "static")
    asyncio.run(_app(update, _OfflinePageGenerator)._regenerate_from_saved_builds())
    assert (update / "index.html").is_file()
    assert (update / "static").is_symlink()
    assert _listing(ROOT / "static") == before
    assert "is a symlink" in caplog.text


def test_real_copy_through_main_is_pruned_to_the_oracle(out_root):
    update = out_root / "u51"
    update.mkdir(parents=True)
    shutil.copy2(FIXTURE, update / "builds.json")
    before = _listing(ROOT / "static")
    asyncio.run(_app(update)._regenerate_from_saved_builds())
    left = {p.relative_to(update / "static").as_posix() for p in (update / "static").rglob("*") if p.is_file()}
    raw = set()
    for page in update.rglob("*.html"):
        raw |= set(RAW_STATIC.findall(page.read_text(encoding="utf-8")))
    raw |= {f"icons/{s}.png" for s in RAW_ICON.findall((update / "builds.json").read_text(encoding="utf-8"))}
    repo = {p.relative_to(ROOT / "static").as_posix() for p in (ROOT / "static").rglob("*") if p.is_file()}
    assert left == raw & repo
    assert 50 < len(left) < 300, len(left)
    assert not [d for d in (update / "static").rglob("*") if d.is_dir() and not any(d.iterdir())]
    assert DeploymentChecker(str(update)).check_5_builds_json_icons()
    for name in ("index.html", "updates.html", "404.html"):   # why the prune scans only the update's pages
        assert "static/" not in (out_root / name).read_text(encoding="utf-8"), name
    assert _listing(ROOT / "static") == before


def _tree(root: Path) -> Path:
    update = root / "output" / "u51"
    for d in ("static/icons", "static/banners", "static/unused", "cards", "trials"):
        (update / d).mkdir(parents=True, exist_ok=True)
    build = {"build_slug": "x", "best_player": {"abilities_bar1": [{"ability_icon": "best", "ability_name": "B"}]},
             "all_players": [{"abilities_bar2": [{"ability_icon": "other", "ability_name": "O"}]}]}
    (update / "builds.json").write_text(json.dumps({"trials": {"T": {"builds": [build]}}}))
    (update / "index.html").write_text("<style>.h{background:url('static/banners/head.png')}</style>"
                                       "<img src=\"static/icons/page.png\"><img src=\"static/icons/gone.png\">"
                                       '<div style="background:url(&quot;static/banners/quoted.png&quot;)">')
    (update / "trials" / "t.html").write_text('<div style="--art: url(\'../static/banners/sub.png\')"></div>')
    for rel in ("icons/best.png", "icons/other.png", "icons/page.png", "icons/unused.png", "banners/head.png",
                "banners/sub.png", "banners/quoted.png", "banners/unused.png", "unused/x.png"):
        (update / "static" / rel).write_bytes(b"x" * 10)
    (update / "cards" / "c.png").write_bytes(b"c")
    (update / "unused.png").write_bytes(b"not in static/")
    return update


def test_prune_dry_run_then_apply(tmp_path):
    update = _tree(tmp_path)
    before = _listing(update)
    dry = prune_update_static(update, "u51", dry_run=True)
    assert _listing(update) == before
    assert dry.removed == ("banners/unused.png", "icons/unused.png", "unused/x.png")
    assert dry.removed_bytes == 30
    assert dry.missing == ("icons/gone.png",) and dry.kept == 6 and not dry.skipped
    outside_static = {k: v for k, v in before.items() if not k.startswith("static")}
    done = prune_update_static(update, "u51")
    assert done.removed == dry.removed and done.kept == 6
    after = _listing(update)
    assert set(before) - set(after) == {"static/banners/unused.png", "static/icons/unused.png",
                                        "static/unused/x.png", "static/unused"}
    assert {k: v for k, v in after.items() if not k.startswith("static")} == outside_static
    assert prune_update_static(update, "u51").removed == ()


def _symlink_static(update, tmp_path):
    real = tmp_path / "repostatic"
    shutil.move(str(update / "static"), real)
    (update / "static").symlink_to(real, target_is_directory=True)
    return real


@pytest.mark.parametrize("case", ["static_link", "update_link", "root_link", "dir_in_static", "file_in_static",
                                  "dir_elsewhere", "prefix", "no_builds", "bad_builds", "no_pages", "no_refs",
                                  "no_static"])
def test_refusals_change_nothing(tmp_path, case):
    update = _tree(tmp_path / "t")
    prefix = "u51"
    if case == "static_link":
        _symlink_static(update, tmp_path)
    elif case == "update_link":
        shutil.move(str(update), tmp_path / "real-u51")
        update.symlink_to(tmp_path / "real-u51", target_is_directory=True)
    elif case == "root_link":
        shutil.move(str(update.parent), tmp_path / "real-output")
        update.parent.symlink_to(tmp_path / "real-output", target_is_directory=True)
    elif case == "dir_in_static":
        (tmp_path / "ext").mkdir()
        (update / "static" / "ext").symlink_to(tmp_path / "ext", target_is_directory=True)
    elif case == "file_in_static":
        (update / "static" / "icons" / "l.png").symlink_to(update / "static" / "icons" / "unused.png")
    elif case == "dir_elsewhere":
        (tmp_path / "ext").mkdir()
        (update / "more").symlink_to(tmp_path / "ext", target_is_directory=True)
    elif case == "prefix":
        prefix = "u5"
    elif case == "no_builds":
        (update / "builds.json").unlink()
    elif case == "bad_builds":
        (update / "builds.json").write_text("{")
    elif case == "no_pages":
        for p in update.rglob("*.html"):
            p.unlink()
    elif case == "no_refs":
        for p in update.rglob("*.html"):
            p.write_text("<html></html>")
    elif case == "no_static":
        shutil.rmtree(update / "static")
    before = _listing(tmp_path)
    result = prune_update_static(update, prefix)
    assert result.skipped and result.removed == ()
    assert _listing(tmp_path) == before


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads any directory")
@pytest.mark.parametrize("mode, reason", [(0, "cannot list"), (0o644, "cannot read")])
def test_a_directory_whose_pages_cannot_be_read_is_refused(tmp_path, mode, reason):
    """Its pages may use files no other page does: never prune past them,
    whether the directory cannot be listed (000) or listed but not entered (644)."""
    update = _tree(tmp_path)
    (update / "nested").mkdir()
    (update / "nested" / "p.html").write_text('<img src="../static/icons/unused.png">')
    (update / "nested").chmod(mode)
    try:
        before = _listing(update / "static")
        result = prune_update_static(update, "u51")
        assert reason in result.skipped and result.removed == ()
        assert _listing(update / "static") == before
    finally:
        (update / "nested").chmod(0o755)


def test_a_dangling_page_link_is_skipped_not_refused(tmp_path):
    """A symlinked page whose target is gone publishes nothing, so it uses nothing."""
    update = _tree(tmp_path)
    (update / "gone.html").symlink_to(tmp_path / "no-such-page.html")
    assert prune_update_static(update, "u51", dry_run=True).removed == (
        "banners/unused.png", "icons/unused.png", "unused/x.png")


@pytest.mark.parametrize("link", ["static", "update"])
def test_deletion_refuses_a_target_outside_the_real_update(tmp_path, monkeypatch, link):
    """Defence in depth: even if _plan stopped refusing a symlinked static/ or
    update dir, nothing behind the link is deleted."""
    update = _tree(tmp_path / "t")
    if link == "static":
        behind = _symlink_static(update, tmp_path)
    else:
        behind = tmp_path / "real-u51"
        shutil.move(str(update), behind)
        update.symlink_to(behind, target_is_directory=True)
    monkeypatch.setattr(static_prune, "_plan", lambda u, p: (set(), {"icons/unused.png": 10}))
    before = _listing(behind)
    with pytest.raises(RuntimeError, match="resolves outside"):
        prune_update_static(update, "u51")
    assert _listing(behind) == before


def test_empty_prefix_on_an_output_root(tmp_path):
    update = _tree(tmp_path)
    assert prune_update_static(update.parent, "").skipped


def _call_lines(fn, name: str) -> list:
    return sorted(n.lineno for n in ast.walk(fn)
                  if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == name)


def test_main_prunes_static_after_the_card_prune_in_both_paths():
    tree = ast.parse((ROOT / "src" / "eso_build_o_rama" / "main.py").read_text(encoding="utf-8"))
    found = {}
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            cards = _call_lines(fn, "prune_social_cards")
            if cards:
                static = _call_lines(fn, "_prune_unused_static")
                found[fn.name] = bool(static) and min(static) > max(cards)
    assert found == {"run": True, "_regenerate_from_saved_builds": True}


def test_a_failing_prune_never_fails_the_run(tmp_path, monkeypatch, caplog):
    from src.eso_build_o_rama import main as main_module

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(main_module, "prune_update_static", boom)
    update = tmp_path / "output" / "u51"
    update.mkdir(parents=True)
    app = main_module.ESOBuildORM.__new__(main_module.ESOBuildORM)
    app.page_generator = type("PG", (), {"output_dir": update, "update_prefix": "u51"})()
    with caplog.at_level(logging.WARNING):
        assert app._prune_unused_static() is None
    assert "Static prune failed" in caplog.text and "disk full" in caplog.text


def _cli(args, env):
    return subprocess.run([sys.executable, "-m", "src.eso_build_o_rama.static_prune", *args],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


def test_cli_is_a_dry_run_by_default_and_imports_nothing_else(tmp_path):
    update = _tree(tmp_path)
    env = {k: v for k, v in os.environ.items() if k not in ("ESOLOGS_ID", "ESOLOGS_SECRET")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    args = ["u51", "--output-root", str(update.parent)]
    before = _listing(update)
    proc = _cli(args, env)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split() == ["u51/static/banners/unused.png", "u51/static/icons/unused.png",
                                   "u51/static/unused/x.png"]
    assert "Would prune 3 unused static files" in proc.stderr
    assert _listing(update) == before
    proc = _cli(args + ["--apply"], env)
    assert proc.returncode == 0 and not (update / "static" / "icons" / "unused.png").exists(), proc.stderr
    _symlink_static(update, tmp_path)
    before = _listing(tmp_path)
    proc = _cli(args + ["--apply"], env)
    assert proc.returncode == 2 and "is a symlink" in proc.stderr and proc.stdout == ""
    assert _listing(tmp_path) == before
    probe = subprocess.run([sys.executable, "-c", "import sys, src.eso_build_o_rama.static_prune; "
                            "print(sorted(m for m in sys.modules if m.startswith(('src.', 'jinja2', 'PIL'))))"],
                           cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert probe.stdout.strip() == "['src.eso_build_o_rama', 'src.eso_build_o_rama.static_prune']", probe.stdout


@pytest.mark.parametrize("prefix", ["u48", "u49", "u50"])
def test_committed_archive_dry_run(prefix):
    update = ROOT / "output" / prefix
    result = prune_update_static(update, prefix, dry_run=True)
    assert not result.skipped and result.missing == ()
    raw = set()
    for page in update.glob("*.html"):
        raw |= set(RAW_STATIC.findall(page.read_text(encoding="utf-8")))
    raw |= {f"icons/{s}.png" for s in RAW_ICON.findall((update / "builds.json").read_text(encoding="utf-8"))}
    assert not set(result.removed) & raw
    assert result.kept == len(raw)
