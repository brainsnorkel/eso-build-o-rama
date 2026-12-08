"""scripts/predeploy_guard.py: the workflow's last check before publishing output/.

Synthetic trees cover each failure on its own; tests/test_page_render.py runs
the guard on a real render with the real root router.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from predeploy_guard import main as guard  # noqa: E402

SITE = "https://esobuild.com"


def _router(target: str, js_target: str = None) -> str:
    js = js_target if js_target is not None else target
    return (f'<html><head><meta http-equiv="refresh" content="3;url={target}"></head>'
            f'<body><script>window.location.replace("{js}");</script></body></html>')


def _page(prefix: str, card: str = None) -> str:
    og = f'<meta property="og:image" content="{SITE}/{prefix}/cards/{card}">' if card else ""
    return f"<html><head>{og}</head><body></body></html>"


def make_site(tmp_path: Path, active="u51", current="u51", pages=("index.html", "a-b-c.html", "sanity's-edge.html")):
    """A minimal good tree: root router -> active update, and a complete current update."""
    out = tmp_path / "output"
    config = {"current_update": current, "active_update": active,
              "updates": {k: {"path_prefix": k, "status": "active"} for k in {active, current}}}
    (tmp_path / "config.json").write_text(json.dumps(config), encoding="utf-8")
    (out / active).mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(_router(f"{active}/index.html"), encoding="utf-8")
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


@pytest.mark.parametrize("router, problem", [
    (_router("u49/index.html"), "redirects to ['u49/index.html']"),
    (_router("u51/index.html", js_target="u49/index.html"), "redirects to"),
    ("<html><body>no redirect</body></html>", "has no redirect"),
])
def test_a_root_page_that_does_not_send_visitors_to_the_active_update_fails(tmp_path, capsys, router, problem):
    out = make_site(tmp_path)
    (out / "index.html").write_text(router, encoding="utf-8")
    assert run(tmp_path, out) == 1
    assert problem in capsys.readouterr().out


def test_a_missing_root_page_fails(tmp_path, capsys):
    out = make_site(tmp_path)
    (out / "index.html").unlink()
    assert run(tmp_path, out) == 1
    assert "output/index.html is missing" in capsys.readouterr().out


def test_the_active_update_page_must_exist(tmp_path, capsys):
    out = make_site(tmp_path)
    (out / "u51" / "index.html").unlink()
    assert run(tmp_path, out, current="") == 1
    assert "output/u51/index.html is missing" in capsys.readouterr().out


def test_deploy_only_mode_checks_only_the_root(tmp_path):
    """No --current-prefix (deploy_only): a sitemap gap is not checked, the root is."""
    out = make_site(tmp_path)
    (out / "u51" / "a-b-c.html").unlink()
    assert run(tmp_path, out, current="") == 0
    (out / "index.html").write_text(_router("u49/index.html"), encoding="utf-8")
    assert run(tmp_path, out, current="") == 1


def test_committed_output_today_would_be_refused_in_deploy_only_mode(capsys):
    """The repo's committed output/ redirects to u49 and has no u51: deploy_only
    would take the site down, so the guard refuses it."""
    committed = ROOT / "output"
    if not (committed / "index.html").is_file() or (committed / "u51" / "index.html").is_file():
        pytest.skip("needs the committed output/ without a generated u51")
    assert guard([str(committed)]) == 1
    assert "not the active update's u51/index.html" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["index.html", "sitemap.xml"])
def test_the_generated_update_needs_its_index_and_sitemap(tmp_path, capsys, name):
    out = make_site(tmp_path)
    (out / "u51" / name).unlink()
    assert run(tmp_path, out) == 1
    assert f"u51/{name} is missing" in capsys.readouterr().out


@pytest.mark.parametrize("content, problem", [
    (None, "builds.json is missing or unreadable"),
    ("{not json", "builds.json is missing or unreadable"),
    ('{"trials": {}}', "builds.json has no trials"),
    ("[]", "builds.json is missing or unreadable"),
])
def test_the_generated_update_needs_builds_with_trials(tmp_path, capsys, content, problem):
    out = make_site(tmp_path)
    builds = out / "u51" / "builds.json"
    if content is None:
        builds.unlink()
    else:
        builds.write_text(content, encoding="utf-8")
    assert run(tmp_path, out) == 1
    assert problem in capsys.readouterr().out


def test_a_sitemap_page_that_failed_to_render_fails(tmp_path, capsys):
    out = make_site(tmp_path)
    (out / "u51" / "sanity's-edge.html").unlink()
    assert run(tmp_path, out) == 1
    assert "1 of 3 URLs in u51/sitemap.xml have no file" in capsys.readouterr().out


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


def test_a_sitemap_url_outside_the_update_fails(tmp_path, capsys):
    out = make_site(tmp_path)
    (out / "u51" / "sitemap.xml").write_text(
        f"<urlset><url><loc>{SITE}/u51/a-b-c.html</loc></url>"
        f"<url><loc>{SITE}/u50/a-b-c.html</loc></url></urlset>", encoding="utf-8")
    assert run(tmp_path, out) == 1
    assert "1 of 2 URLs in u51/sitemap.xml have no file in u51/" in capsys.readouterr().out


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
