"""scripts/predeploy_guard.py: the workflow's last check before publishing output/.

Synthetic trees cover each failure on its own; tests/test_page_render.py runs
the guard on a real render with the real root router. The published-size check
is compared with Python's tarfile writing the same tree, and with GNU tar
running upload-pages-artifact's own command where GNU tar is installed (CI);
tests/test_published_size.py projects the committed tree.
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import predeploy_guard  # noqa: E402
from predeploy_guard import main as guard, published_size, update_prefix  # noqa: E402

SITE = "https://esobuild.com"
ERROR = "::error title=Pre-deploy guard::"


def errors(printed: str) -> list:
    """The guard's error messages, in order (one per ::error line)."""
    return [line[len(ERROR):] for line in printed.splitlines() if line.startswith(ERROR)]


def _router(target: str, js_target: str = None) -> str:
    js = js_target if js_target is not None else target
    return (f'<html><head><meta http-equiv="refresh" content="3;url={target}"></head>'
            f'<body><script>window.location.replace("{js}");</script></body></html>')


def _page(prefix: str, card: str = None) -> str:
    og = f'<meta property="og:image" content="{SITE}/{prefix}/cards/{card}">' if card else ""
    return f"<html><head>{og}</head><body></body></html>"


def make_site(tmp_path: Path, active="u51", current="u51", pages=("index.html", "a-b-c.html", "sanity's-edge.html"),
              prefixes=None):
    """A minimal good tree: root router -> active update, and a complete current update.
    active and current are path prefixes; prefixes maps them to config keys when
    the two differ (path_prefix != key)."""
    out = tmp_path / "output"
    keys = prefixes or {}
    config = {"current_update": keys.get(current, current), "active_update": keys.get(active, active),
              "updates": {keys.get(k, k): {"path_prefix": k, "status": "active"} for k in {active, current}}}
    (tmp_path / "config.json").write_text(json.dumps(config), encoding="utf-8")
    (out / active).mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(_router(f"{active}/index.html"), encoding="utf-8")
    (out / "404.html").write_text("<html>not found</html>", encoding="utf-8")
    (out / active / "index.html").write_text(_page(active), encoding="utf-8")
    update = out / current
    update.mkdir(parents=True, exist_ok=True)
    (update / "cards").mkdir(exist_ok=True)
    locs = []
    for i, name in enumerate(pages):
        card = f"page-{i:010x}.png"
        (update / "cards" / card).write_bytes(b"png")
        (update / name).write_text(_page(current, card), encoding="utf-8")
        locs.append(f"<url><loc>{SITE}/{current}/{name}</loc></url>")
    (update / "sitemap.xml").write_text(f"<urlset>{''.join(locs)}</urlset>", encoding="utf-8")
    (update / "builds.json").write_text(json.dumps({"trials": {"Rockgrove": {"builds": []}}}), encoding="utf-8")
    return out


def run(tmp_path, out, current="u51"):
    args = [str(out), "--config", str(tmp_path / "config.json")]
    if current:
        args += ["--current-prefix", current]
    return guard(args)


def test_a_complete_site_passes(tmp_path, capsys):
    out = make_site(tmp_path)
    assert run(tmp_path, out) == 0
    printed = capsys.readouterr().out
    assert "0 error(s), 0 warning(s)" in printed
    assert "all 3 URLs in u51/sitemap.xml have a file" in printed  # the apostrophe URL resolved


WRONG_ROUTER = ("output/index.html redirects to {}, not the active update's u51/index.html "
                "(root pages were not regenerated?)")


@pytest.mark.parametrize("router, problem", [
    (_router("u49/index.html"), WRONG_ROUTER.format(["u49/index.html"])),
    (_router("u51/index.html", js_target="u49/index.html"), WRONG_ROUTER.format(["u49/index.html", "u51/index.html"])),
    (_router("u49/index.html", js_target="u51/index.html"), WRONG_ROUTER.format(["u49/index.html", "u51/index.html"])),
    # Targets that end in (or contain) u51/index.html but are not it: the match is exact.
    (_router("xu51/index.html"), WRONG_ROUTER.format(["xu51/index.html"])),
    (_router("/u51/index.html"), WRONG_ROUTER.format(["/u51/index.html"])),
    (_router("../old/u51/index.html"), WRONG_ROUTER.format(["../old/u51/index.html"])),
    (_router("https://example.com/u51/index.html"), WRONG_ROUTER.format(["https://example.com/u51/index.html"])),
    (_router("u51/index.html?v=2"), WRONG_ROUTER.format(["u51/index.html?v=2"])),
    ("<html><body>no redirect</body></html>", "output/index.html has no redirect (meta refresh or location.replace)"),
])
def test_a_root_page_that_does_not_send_visitors_to_the_active_update_fails(tmp_path, capsys, router, problem):
    """Both redirects must point at the active update: a browser without JS
    follows the meta refresh, one with JS follows location.replace."""
    out = make_site(tmp_path)
    (out / "index.html").write_text(router, encoding="utf-8")
    assert run(tmp_path, out) == 1
    assert errors(capsys.readouterr().out) == [problem]


@pytest.mark.parametrize("active", [None, "", "absent"])
def test_a_config_without_an_active_update_fails_by_name(tmp_path, capsys, active):
    """Not 'redirects to ..., not the active update's None/index.html': the
    router and the update are fine, only the config is missing its pointer."""
    out = make_site(tmp_path)
    config = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    if active == "absent":
        del config["active_update"]
    else:
        config["active_update"] = active
    (tmp_path / "config.json").write_text(json.dumps(config), encoding="utf-8")
    assert run(tmp_path, out) == 1
    assert errors(capsys.readouterr().out) == ["update_config.json has no active_update"]


def test_a_missing_root_page_fails(tmp_path, capsys):
    out = make_site(tmp_path)
    (out / "index.html").unlink()
    assert run(tmp_path, out) == 1
    assert errors(capsys.readouterr().out) == ["output/index.html is missing"]


def test_the_active_update_page_must_exist(tmp_path, capsys):
    out = make_site(tmp_path)
    (out / "u51" / "index.html").unlink()
    assert run(tmp_path, out, current="") == 1
    assert errors(capsys.readouterr().out) == ["the active update's page output/u51/index.html is missing"]


def test_the_root_follows_path_prefix_not_the_config_key(tmp_path, capsys):
    """active_update is a key; the router and the files use its path_prefix."""
    out = make_site(tmp_path, active="live51", current="live51", prefixes={"live51": "u51"})
    assert run(tmp_path, out, current="live51") == 0, capsys.readouterr().out
    capsys.readouterr()
    (out / "u51").mkdir()
    (out / "u51" / "index.html").write_text(_page("u51"), encoding="utf-8")
    (out / "index.html").write_text(_router("u51/index.html"), encoding="utf-8")   # the key, not the prefix
    assert run(tmp_path, out, current="live51") == 1
    assert errors(capsys.readouterr().out) == [
        "output/index.html redirects to ['u51/index.html'], not the active update's live51/index.html "
        "(root pages were not regenerated?)"]


def test_deploy_only_mode_checks_only_the_root(tmp_path):
    """No --current-prefix (deploy_only): a sitemap gap is not checked, the root is."""
    out = make_site(tmp_path)
    (out / "u51" / "a-b-c.html").unlink()
    assert run(tmp_path, out, current="") == 0
    (out / "index.html").write_text(_router("u49/index.html"), encoding="utf-8")
    assert run(tmp_path, out, current="") == 1


def test_a_missing_404_page_only_warns(tmp_path, capsys):
    """404.html is never committed, so a deploy_only run lacks it: say so, but
    do not refuse the deploy (dead links get GitHub's default 404 meanwhile)."""
    out = make_site(tmp_path)
    (out / "404.html").unlink()
    for current in ("u51", ""):
        assert run(tmp_path, out, current=current) == 0
        printed = capsys.readouterr().out
        assert errors(printed) == []
        assert "::warning title=Pre-deploy guard::output/404.html is missing" in printed
    (out / "404.html").write_text("<html>not found</html>", encoding="utf-8")
    assert run(tmp_path, out, current="") == 0
    assert "OK   output/404.html exists" in capsys.readouterr().out


def test_committed_output_today_would_be_refused_in_deploy_only_mode(capsys):
    """The current update is built by CI and not committed, so while it is also
    the active update (data/update_config.json), the committed output/ has no
    page for the root to send visitors to: deploy_only would take the site
    down, and the guard refuses it."""
    config = json.loads((ROOT / "data" / "update_config.json").read_text(encoding="utf-8"))
    active = update_prefix(config, config["active_update"])
    current = update_prefix(config, config["current_update"])
    committed = ROOT / "output"
    if active != current or not (committed / "index.html").is_file() or (committed / active / "index.html").is_file():
        pytest.skip(f"needs the committed output/ without the active update {active} (also the current update)")
    assert guard([str(committed)]) == 1
    found = errors(capsys.readouterr().out)
    assert f"the active update's page output/{active}/index.html is missing" in found, found


@pytest.mark.parametrize("name", ["index.html", "sitemap.xml"])
def test_the_generated_update_needs_its_index_and_sitemap(tmp_path, capsys, name):
    """The generated update (u52) is not the active one (u51), so the root check
    passes and only the update check can fail. (With one update for both, the
    root check's 'output/u51/index.html is missing' matched this test too.)"""
    out = make_site(tmp_path, active="u51", current="u52")
    (out / "u52" / name).unlink()
    assert run(tmp_path, out, current="u52") == 1
    found = errors(capsys.readouterr().out)
    expected = [f"u52/{name} is missing"]
    if name == "index.html":   # the sitemap lists it
        expected.append("1 of 3 URLs in u52/sitemap.xml have no file in u52/ (pages that failed to render?), "
                        "e.g. ['https://esobuild.com/u52/index.html']")
    assert found == expected


@pytest.mark.parametrize("content, problem", [
    (None, "builds.json is missing or unreadable"),
    ("{not json", "builds.json is missing or unreadable"),
    ('{"trials": {}}', "builds.json has no trials"),
    ('{"trials": null}', "builds.json has no trials"),
    ('{"last_full_update": null}', "builds.json has no trials"),
    ("[]", "builds.json is missing or unreadable"),
    (b'{"trials": {"Rockgrove\xff": {}}}', "builds.json is missing or unreadable"),   # not UTF-8
])
def test_the_generated_update_needs_builds_with_trials(tmp_path, capsys, content, problem):
    out = make_site(tmp_path)
    builds = out / "u51" / "builds.json"
    if content is None:
        builds.unlink()
    elif isinstance(content, bytes):
        builds.write_bytes(content)
    else:
        builds.write_text(content, encoding="utf-8")
    assert run(tmp_path, out) == 1
    found = errors(capsys.readouterr().out)
    assert len(found) == 1 and found[0].startswith(f"u51/{problem}"), found


def test_a_sitemap_page_that_failed_to_render_fails(tmp_path, capsys):
    out = make_site(tmp_path)
    (out / "u51" / "sanity's-edge.html").unlink()
    assert run(tmp_path, out) == 1
    assert errors(capsys.readouterr().out) == [
        "1 of 3 URLs in u51/sitemap.xml have no file in u51/ (pages that failed to render?), "
        "e.g. [\"https://esobuild.com/u51/sanity's-edge.html\"]"]


def test_an_empty_sitemap_fails(tmp_path, capsys):
    out = make_site(tmp_path)
    (out / "u51" / "sitemap.xml").write_text("<urlset></urlset>", encoding="utf-8")
    assert run(tmp_path, out) == 1
    assert "lists no URLs" in capsys.readouterr().out


def test_encoded_and_escaped_sitemap_urls_resolve(tmp_path):
    out = make_site(tmp_path)
    (out / "u51" / "sitemap.xml").write_text(
        f"<urlset><url><loc>{SITE}/u51/sanity%27s-edge.html</loc></url>"
        f"<url><loc>{SITE}/u51/sanity&apos;s-edge.html</loc></url>"
        f"<url><loc>{SITE}/u51/</loc></url></urlset>", encoding="utf-8")
    assert run(tmp_path, out) == 0


def test_sitemap_urls_resolve_whatever_the_site_base_url(tmp_path):
    """Dev builds write github.io project URLs; only the /<update>/ segment matters."""
    out = make_site(tmp_path)
    base = "https://brainsnorkel.github.io/eso-build-o-rama"
    (out / "u51" / "sitemap.xml").write_text(
        f"<urlset><url><loc>{base}/u51/a-b-c.html</loc></url>"
        f"<url><loc>{base}/u51/sanity's-edge.html</loc></url></urlset>", encoding="utf-8")
    assert run(tmp_path, out) == 0


def _sitemap(out, *urls):
    (out / "u51" / "sitemap.xml").write_text(
        "<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in urls) + "</urlset>", encoding="utf-8")


def _plant(out, rel):
    """A file at output/<rel>, so a URL that names it would resolve if the guard
    looked outside the update directory."""
    path = out / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_page("u51"), encoding="utf-8")


@pytest.mark.parametrize("outside, planted", [
    (f"{SITE}/u50/a-b-c.html", "u50/a-b-c.html"),             # another update
    (f"{SITE}/xu51/a-b-c.html", "xu51/a-b-c.html"),           # /xu51/ is not /u51/
    (f"{SITE}/u51/u51/a-b-c.html", None),                      # the prefix twice names u51/u51/a-b-c.html
])
def test_a_sitemap_url_outside_the_update_fails(tmp_path, capsys, outside, planted):
    """Each URL names a file that does not exist in u51/, though a file of the
    same name does (u51/a-b-c.html, and a planted one outside u51/): only the
    /u51/ segment and the path after it decide."""
    out = make_site(tmp_path)
    if planted:
        _plant(out, planted)
    _sitemap(out, f"{SITE}/u51/a-b-c.html", outside)
    assert run(tmp_path, out) == 1
    assert errors(capsys.readouterr().out) == [
        f"1 of 2 URLs in u51/sitemap.xml have no file in u51/ (pages that failed to render?), e.g. ['{outside}']"]


def test_the_prefix_twice_resolves_to_the_nested_file(tmp_path):
    out = make_site(tmp_path)
    _plant(out, "u51/u51/a-b-c.html")
    _sitemap(out, f"{SITE}/u51/u51/a-b-c.html")
    assert run(tmp_path, out) == 0


def test_a_nested_directory_url_names_its_index_page(tmp_path, capsys):
    """/u51/sub/ is u51/sub/index.html, as /u51/ is u51/index.html."""
    out = make_site(tmp_path)
    _plant(out, "u51/sub/index.html")
    _sitemap(out, f"{SITE}/u51/sub/", f"{SITE}/u51/sub/?x=1#y")
    assert run(tmp_path, out) == 0, capsys.readouterr().out
    capsys.readouterr()
    (out / "u51" / "sub" / "index.html").unlink()
    assert run(tmp_path, out) == 1
    assert errors(capsys.readouterr().out) == [
        f"2 of 2 URLs in u51/sitemap.xml have no file in u51/ (pages that failed to render?), "
        f"e.g. ['{SITE}/u51/sub/', '{SITE}/u51/sub/?x=1#y']"]


def test_query_and_fragment_are_not_part_of_the_file_name(tmp_path, capsys):
    out = make_site(tmp_path)
    _sitemap(out, f"{SITE}/u51/a-b-c.html?utm=x", f"{SITE}/u51/a-b-c.html#builds",
             f"{SITE}/u51/?ref=y#top", f"{SITE}/u51/sanity&apos;s-edge.html?a=1&amp;b=2")
    assert run(tmp_path, out) == 0, capsys.readouterr().out
    capsys.readouterr()
    (out / "u51" / "a-b-c.html").unlink()
    assert run(tmp_path, out) == 1
    assert errors(capsys.readouterr().out) == [
        f"2 of 4 URLs in u51/sitemap.xml have no file in u51/ (pages that failed to render?), "
        f"e.g. ['{SITE}/u51/a-b-c.html?utm=x', '{SITE}/u51/a-b-c.html#builds']"]


def test_files_that_are_not_utf8_do_not_crash_the_guard(tmp_path, capsys):
    """A stray byte in the router, sitemap or a page is read with replacement,
    not a traceback (which would end the step without the guard's report)."""
    out = make_site(tmp_path)
    (out / "index.html").write_bytes(_router("u51/index.html").encode() + b"<!-- caf\xe9 -->")
    sitemap = out / "u51" / "sitemap.xml"
    sitemap.write_bytes(sitemap.read_bytes().replace(b"<urlset>", b"<urlset><!-- \xff -->"))
    page = out / "u51" / "a-b-c.html"
    page.write_bytes(page.read_bytes().replace(b"<body>", b"<body>\x92"))
    assert run(tmp_path, out) == 0
    assert "0 error(s), 0 warning(s)" in capsys.readouterr().out


def test_a_card_outside_the_update_cards_dir_does_not_count(tmp_path, capsys):
    out = make_site(tmp_path)
    (out / "u51" / "static").mkdir()
    (out / "u51" / "static" / "old.png").write_bytes(b"png")
    (out / "u51" / "a-b-c.html").write_text(
        f'<html><head><meta property="og:image" content="{SITE}/u51/static/old.png"></head></html>', encoding="utf-8")
    assert run(tmp_path, out) == 0
    assert "1 of 3 pages in u51/ have no social card file" in capsys.readouterr().out


def test_missing_cards_only_warn(tmp_path, capsys):
    """Cards are cosmetic: a page without one must not hold back the hourly update."""
    out = make_site(tmp_path)
    for card in (out / "u51" / "cards").iterdir():
        card.unlink()
    (out / "u51" / "a-b-c.html").write_text(_page("u51"), encoding="utf-8")   # no og:image at all
    assert run(tmp_path, out) == 0
    printed = capsys.readouterr().out
    assert "::warning" in printed and "3 of 3 pages in u51/ have no social card file" in printed


def test_during_a_flip_the_root_follows_active_and_the_scan_checks_current(tmp_path):
    """current_update (being generated) can differ from active_update (where the root points)."""
    out = make_site(tmp_path, active="u51", current="u52")
    assert run(tmp_path, out, current="u52") == 0
    (out / "u52" / "a-b-c.html").unlink()
    assert run(tmp_path, out, current="u52") == 1


def test_an_unreadable_config_fails(tmp_path, capsys):
    out = make_site(tmp_path)
    (tmp_path / "config.json").write_text("{", encoding="utf-8")
    assert run(tmp_path, out) == 1
    assert "cannot read" in capsys.readouterr().out


# --- Published size: the tar upload-pages-artifact builds ---------------------

WARNING = "::warning title=Pre-deploy guard::"


def warnings_of(printed: str) -> list:
    return [line[len(WARNING):] for line in printed.splitlines() if line.startswith(WARNING)]


def tricky_tree(tmp_path: Path) -> Path:
    """A tree with every case the size model has a rule for."""
    out = tmp_path / "output"
    (out / "u51" / "cards").mkdir(parents=True)
    (out / "u51" / "static" / "icons").mkdir(parents=True)
    (out / "index.html").write_bytes(b"x" * 511)
    (out / "u51" / "a.html").write_bytes(b"y" * 512)                    # exactly one block
    (out / "u51" / "b.html").write_bytes(b"z" * 513)
    (out / "u51" / "empty.txt").write_bytes(b"")
    (out / "u51" / ("m" * 93 + ".html")).write_bytes(b"100")            # ./u51/ + 94 = exactly 100 bytes
    (out / "u51" / ("k" * 94 + ".html")).write_bytes(b"101")            # 101 bytes: a LongLink member
    (out / "u51" / ("d" * 93)).mkdir()                                  # ./u51/ + 93 + / = 100 bytes
    (out / "u51" / ("d" * 93) / "f").write_bytes(b"f")                  # 102 bytes
    (out / "u51" / ("sanity’s-edge-" + "q" * 120 + ".html")).write_bytes(b"utf-8")  # multi-byte, long
    (out / "u51" / ("é" * 47 + ".html")).write_bytes(b"e")              # 99 characters, 146 bytes
    (out / "u51" / "cards" / "c.png").write_bytes(os.urandom(5000))
    (out / "u51" / "static" / "icons" / "i.png").write_bytes(os.urandom(777))
    # Never published: dot-names at any depth (.git and .github, and include-hidden-files: false)
    (out / ".nojekyll").write_bytes(b"")
    (out / ".git").mkdir()
    (out / ".git" / "big").write_bytes(b"0" * 100_000)
    (out / ".github").mkdir()
    (out / ".github" / "x.yml").write_bytes(b"x")
    (out / "u51" / ".hidden").mkdir()
    (out / "u51" / ".hidden" / "x").write_bytes(b"x" * 2000)
    (out / "u51" / ".builds.json.abc.tmp").write_bytes(b"{}" * 300)
    # Links are published as full copies (--dereference --hard-dereference)
    (out / "u52").mkdir()
    (out / "u52" / "static").symlink_to("../u51/static", target_is_directory=True)
    (out / "u52" / "a.html").symlink_to("../u51/a.html")
    os.link(out / "u51" / "cards" / "c.png", out / "u52" / "c.png")
    return out


def tarfile_bytes(out: Path) -> int:
    """Python's tarfile writing the tree as the action does: GNU format, symlinks
    followed, hard links copied, every dot-name left out."""
    def published(info):
        return None if any(part.startswith(".") and part != "." for part in info.name.split("/")) else info
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.GNU_FORMAT, dereference=True) as tar:
        tar.add(str(out), arcname=".", filter=published)
    return len(buf.getvalue())


def gnu_tar():
    """GNU tar as tar (the ubuntu runner, so CI) or gtar, else None."""
    for name in ("tar", "gtar"):
        path = shutil.which(name)
        if path:
            proc = subprocess.run([path, "--version"], capture_output=True, encoding="utf-8", errors="replace")
            if proc.returncode == 0 and "GNU tar" in proc.stdout:
                return path
    return None


def test_the_size_model_matches_tarfile_on_a_tree_with_every_case(tmp_path):
    out = tricky_tree(tmp_path)
    size = published_size(out)
    assert size.tar_bytes == tarfile_bytes(out)
    assert size.tar_bytes % predeploy_guard.TAR_RECORD == 0
    assert size.problems == []
    assert sorted(size.symlinks) == ["u52/a.html", "u52/static"]
    # The links are counted as the copies tar stores: 2 + 9 + 2 + 1 files
    assert size.files == 14
    assert {"u51", "u52", "(root files)"} == set(size.by_top)


@pytest.mark.skipif(gnu_tar() is None, reason="GNU tar is not installed (it is on the ubuntu runner)")
def test_the_size_model_matches_the_actions_own_tar_command(tmp_path):
    """The command from upload-pages-artifact@v5's action.yml, run for real."""
    out = tricky_tree(tmp_path)
    artifact = tmp_path / "artifact.tar"
    subprocess.run([gnu_tar(), "--dereference", "--hard-dereference", "--directory", str(out),
                    "-cf", str(artifact), "--exclude=.git", "--exclude=.github", "--exclude=.[^/]*", "."],
                   check=True, capture_output=True)
    assert published_size(out).tar_bytes == artifact.stat().st_size


def test_dot_names_are_not_counted(tmp_path):
    out = make_site(tmp_path)
    before = published_size(out).tar_bytes
    (out / ".git").mkdir()
    (out / ".git" / "pack").write_bytes(b"0" * 1_000_000)
    (out / "u51" / ".hidden.json").write_bytes(b"0" * 100_000)
    assert published_size(out).tar_bytes == before


def test_size_overrides_count_a_file_at_its_transformed_size(tmp_path):
    out = make_site(tmp_path)
    (out / "u51" / "builds.json").write_bytes(b" " * 100_000)
    pretty = published_size(out)
    compact = published_size(out, {"u51/builds.json": 1})
    assert pretty.tar_bytes - compact.tar_bytes == pytest.approx(100_000 - 512, abs=predeploy_guard.TAR_RECORD)
    assert pretty.file_bytes - compact.file_bytes == 100_000 - 1


def _size_lines(printed: str) -> list:
    return [line for line in printed.splitlines() if "output/ publishes" in line]


def test_a_complete_site_reports_its_published_size(tmp_path, capsys):
    out = make_site(tmp_path)
    size = published_size(out).tar_bytes
    assert run(tmp_path, out) == 0
    printed = capsys.readouterr().out
    assert "0 error(s), 0 warning(s)" in printed
    assert _size_lines(printed) == [
        f"OK   output/ publishes {size / 1e6:,.1f} MB ({size / 2**20:,.1f} MiB, {size:,} bytes, 10 files) as "
        f"upload-pages-artifact tars it (warning at 850.0 MB, limit 1,000.0 MB)"]


def test_the_lines_are_850_mb_and_10_to_the_9_bytes():
    assert (predeploy_guard.SIZE_WARN, predeploy_guard.SIZE_LIMIT) == (850_000_000, 1_000_000_000)


@pytest.mark.parametrize("current", ["u51", ""])
def test_over_the_warning_line_warns_and_names_the_largest_directories(tmp_path, capsys, monkeypatch, current):
    out = make_site(tmp_path)
    (out / "u51" / "big.bin").write_bytes(b"0" * 50_000)
    size = published_size(out)
    monkeypatch.setattr(predeploy_guard, "SIZE_WARN", size.tar_bytes)       # at the line
    assert run(tmp_path, out, current=current) == 0
    printed = capsys.readouterr().out
    assert errors(printed) == []
    u51, root = size.by_top["u51"], size.by_top["(root files)"]
    assert warnings_of(printed) == [
        f"output/ publishes {size.tar_bytes / 1e6:,.1f} MB ({size.tar_bytes / 2**20:,.1f} MiB, {size.tar_bytes:,} "
        f"bytes, 11 files) as upload-pages-artifact tars it, at or over the {size.tar_bytes / 1e6:,.1f} MB warning "
        f"line; deploys fail above 1,000.0 MB. Largest: u51 {u51 / 1e6:,.1f} MB, (root files) {root / 1e6:,.1f} MB. "
        f'Cut what is published before the next update flip: see "Published size" in scripts/README.md']
    monkeypatch.setattr(predeploy_guard, "SIZE_WARN", size.tar_bytes + 1)   # just under it
    assert run(tmp_path, out, current=current) == 0
    assert warnings_of(capsys.readouterr().out) == []


@pytest.mark.parametrize("current", ["u51", ""])
def test_over_the_limit_fails_in_both_modes(tmp_path, capsys, monkeypatch, current):
    """A scan run and deploy_only (no --current-prefix) both measure the tree."""
    out = make_site(tmp_path)
    size = published_size(out)
    monkeypatch.setattr(predeploy_guard, "SIZE_WARN", 1)
    monkeypatch.setattr(predeploy_guard, "SIZE_LIMIT", size.tar_bytes)      # at the limit: passes
    assert run(tmp_path, out, current=current) == 0
    assert errors(capsys.readouterr().out) == []
    monkeypatch.setattr(predeploy_guard, "SIZE_LIMIT", size.tar_bytes - 1)  # one byte over: fails
    assert run(tmp_path, out, current=current) == 1
    printed = capsys.readouterr().out
    limit = (size.tar_bytes - 1) / 1e6
    u51, root = size.by_top["u51"], size.by_top["(root files)"]
    assert errors(printed) == [
        f"output/ publishes {size.tar_bytes / 1e6:,.1f} MB ({size.tar_bytes / 2**20:,.1f} MiB, {size.tar_bytes:,} "
        f"bytes, 10 files) as upload-pages-artifact tars it, over the {limit:,.1f} MB limit (GitHub Pages: sites "
        f"may be no larger than 1 GB). Deploy refused; the live site stays as it was. Largest: u51 "
        f"{u51 / 1e6:,.1f} MB, (root files) {root / 1e6:,.1f} MB. Publish less before deploying: see "
        f'"Published size" in scripts/README.md']
    assert warnings_of(printed) == []   # the error replaces the warning


def _sparse(path: Path, size: int) -> None:
    """A file of that size that takes almost no disk space."""
    with open(path, "wb") as f:
        f.truncate(size)


@pytest.mark.parametrize("data, expect", [
    (849_000_000, (0, [], [])),
    (850_000_000, (0, [], ["at or over the 850.0 MB warning line"])),
    (999_000_000, (0, [], ["at or over the 850.0 MB warning line"])),
    (1_000_000_000, (1, ["over the 1,000.0 MB limit"], [])),
])
def test_the_real_lines_with_a_sparse_file(tmp_path, capsys, data, expect):
    """The real thresholds, with the published bytes in one sparse file. The tar
    adds headers and padding, so a file of exactly 10^9 bytes is over the limit."""
    out = make_site(tmp_path)
    _sparse(out / "u51" / "huge.bin", data)
    code = run(tmp_path, out)
    printed = capsys.readouterr().out
    assert code == expect[0]
    found_errors, found_warnings = errors(printed), warnings_of(printed)
    assert len(found_errors) == len(expect[1]) and all(e in f for e, f in zip(expect[1], found_errors)), printed
    assert len(found_warnings) == len(expect[2]) and all(w in f for w, f in zip(expect[2], found_warnings)), printed


def test_symlinks_are_counted_as_copies_and_warned_about(tmp_path, capsys):
    out = make_site(tmp_path)
    (out / "shared").mkdir()
    (out / "shared" / "icon.png").write_bytes(os.urandom(3000))
    before = published_size(out).tar_bytes
    (out / "u51" / "static").symlink_to("../shared", target_is_directory=True)
    assert published_size(out).tar_bytes > before
    assert run(tmp_path, out) == 0
    assert warnings_of(capsys.readouterr().out) == [
        "1 symlink(s) in output/ are published as full copies of their targets (upload-pages-artifact tars "
        "with --dereference), so they save no space, e.g. ['u51/static']"]


@pytest.mark.parametrize("link, target, problem", [
    ("u51/loop", "..", "output/u51/loop: a symlink loop (it leads back to output/, and tar follows every symlink)"),
    ("u51/sub/up", "..",
     "output/u51/sub/up: a symlink loop (it leads back to output/u51, and tar follows every symlink)"),
    ("u51/gone.png", "missing.png",
     "output/u51/gone.png: No such file or directory (a broken symlink? tar follows every symlink)"),
])
def test_a_symlink_tar_cannot_follow_fails_by_name(tmp_path, capsys, link, target, problem):
    """No hang, no traceback: the guard names the link and refuses the deploy."""
    out = make_site(tmp_path)
    (out / "u51" / "sub").mkdir()
    (out / link).symlink_to(target)
    assert run(tmp_path, out) == 1
    found = errors(capsys.readouterr().out)
    assert found == [f"{problem}: upload-pages-artifact cannot archive it"]
