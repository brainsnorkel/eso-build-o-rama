"""scripts/publish_transforms.py: what the deploy changes in output/ before upload.

The workflow's "Minify published builds.json" step runs it on every
output/<prefix>/builds.json (tests/test_deploy_workflow.py pins the step), and
tests/test_published_size.py uses the same functions to project the published
size of the committed tree.
"""
import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import publish_transforms  # noqa: E402
from publish_transforms import TransformError, compact_json, main as minify, minified_sizes  # noqa: E402

ERROR = "::error title=Minify published builds.json::"

# Every kind of JSON value, keys out of sorted order, and text that needs care:
# raw non-ASCII, escapes, control characters, spaces and JSON-like text in strings.
DATA = {
    "trials": {
        "Sanity's Edge": {"builds": [{
            "zeta": 1, "alpha": -0.0, "mid": [1.5, 1e-07, 1e+20, 12345678901234567890, 0, -3,
                    323149.53147932113, 92.13655686436076, 0.30000000000000004, 5e-324],
            "name": "Ansuul’s Torment – Ébène 🗡", "quote": 'say "hi" \\ back',
            "control": "tab\there\nline\r\u0001\u001f", "spaces": "  a  :  b , c  ",
            "json_like": '{"x": [1, 2]}', "empty": {}, "none": [], "flags": [True, False, None],
        }]},
        "Rockgrove": {"builds": []},
    },
    "last_full_update": None,
}

# Strings or insignificant whitespace, for stripping the whitespace by hand
TOKENS = re.compile(r'("(?:[^"\\]|\\.)*")|[ \t\n\r]+')


def datastore_bytes(value) -> bytes:
    """builds.json as DataStore.save writes it (json.dump, indent=2, ensure_ascii=False)."""
    return json.dumps(value, indent=2, ensure_ascii=False).encode("utf-8")


def site(tmp_path: Path, files: dict) -> Path:
    out = tmp_path / "output"
    for rel, data in files.items():
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return out


def test_minify_is_lossless(tmp_path):
    raw = datastore_bytes(DATA)
    out = site(tmp_path, {"u51/builds.json": raw})
    assert minify([str(out)]) == 0
    after = (out / "u51" / "builds.json").read_bytes()
    assert len(after) < len(raw) / 1.2
    # The same value, keys in the same order
    assert json.loads(after) == json.loads(raw) == DATA
    assert json.dumps(json.loads(after)) == json.dumps(DATA)
    # Byte for byte the original with its insignificant whitespace removed:
    # every string, number and non-ASCII character is written as it was
    stripped = TOKENS.sub(lambda m: m.group(1) or "", raw.decode("utf-8")).encode("utf-8")
    assert after == stripped
    assert "Ansuul’s Torment – Ébène 🗡".encode("utf-8") in after


def test_minify_is_idempotent(tmp_path):
    out = site(tmp_path, {"u51/builds.json": datastore_bytes(DATA)})
    assert minify([str(out)]) == 0
    path = out / "u51" / "builds.json"
    once, stamp = path.read_bytes(), path.stat().st_mtime_ns
    assert minify([str(out)]) == 0
    assert path.read_bytes() == once
    assert path.stat().st_mtime_ns == stamp   # an already compact file is not rewritten


def test_an_ascii_file_keeps_its_unicode_escapes(tmp_path):
    raw = json.dumps(DATA, indent=2, ensure_ascii=True).encode("ascii")
    out = site(tmp_path, {"u50/builds.json": raw})
    assert minify([str(out)]) == 0
    after = (out / "u50" / "builds.json").read_bytes()
    assert after.isascii() and b"\\u2019" in after
    assert after == TOKENS.sub(lambda m: m.group(1) or "", raw.decode("ascii")).encode("ascii")
    assert json.loads(after) == DATA


def test_every_update_is_minified_and_nothing_else(tmp_path, capsys):
    pretty = datastore_bytes({"trials": {"A": {"builds": [1, 2]}}})
    out = site(tmp_path, {"u48/builds.json": pretty, "u49/builds.json": pretty, "u51/builds.json": pretty,
                          "builds.json": pretty, "u51/sub/builds.json": pretty, "u51/other.json": pretty,
                          ".hidden/builds.json": pretty})
    assert minify([str(out)]) == 0
    compact = b'{"trials":{"A":{"builds":[1,2]}}}'
    for rel in ("u48/builds.json", "u49/builds.json", "u51/builds.json"):
        assert (out / rel).read_bytes() == compact, rel
    for rel in ("builds.json", "u51/sub/builds.json", "u51/other.json", ".hidden/builds.json"):
        assert (out / rel).read_bytes() == pretty, rel
    printed = capsys.readouterr().out
    assert f"minified 3 of 3 builds.json: {3 * len(pretty):,} -> {3 * len(compact):,} bytes" in printed
    assert sorted(minified_sizes(out)) == ["u48/builds.json", "u49/builds.json", "u51/builds.json"]


@pytest.mark.parametrize("bad", [
    b'{"trials": {',                       # cut off
    b"",                                    # empty
    b'{"trials": {"Rockgrove\xff": {}}}',   # not UTF-8
    b'\xef\xbb\xbf{"trials": {}}',          # a byte order mark
])
def test_a_file_that_is_not_json_is_left_unchanged_and_stops_the_run(tmp_path, capsys, bad):
    good = datastore_bytes(DATA)
    out = site(tmp_path, {"u50/builds.json": bad, "u51/builds.json": good})
    assert minify([str(out)]) == 1
    assert (out / "u50" / "builds.json").read_bytes() == bad
    printed = capsys.readouterr().out
    found = [line for line in printed.splitlines() if line.startswith(ERROR)]
    assert len(found) == 1 and "u50/builds.json is not valid UTF-8 JSON" in found[0], printed
    assert found[0].endswith("left unchanged")
    assert "1 refused, deploy stopped" in printed
    # The other file is still minified, and no temporary file is left behind
    assert json.loads((out / "u51" / "builds.json").read_bytes()) == DATA
    assert sorted(p.name for p in (out / "u50").iterdir()) == ["builds.json"]
    with pytest.raises(TransformError):
        compact_json(bad)


def test_a_failed_write_leaves_the_original_and_no_temporary_file(tmp_path, monkeypatch):
    raw = datastore_bytes(DATA)
    out = site(tmp_path, {"u51/builds.json": raw})

    def fail(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(publish_transforms.os, "replace", fail)
    assert minify([str(out)]) == 1
    assert (out / "u51" / "builds.json").read_bytes() == raw
    assert sorted(p.name for p in (out / "u51").iterdir()) == ["builds.json"]


def test_the_file_mode_is_kept(tmp_path):
    out = site(tmp_path, {"u51/builds.json": datastore_bytes(DATA)})
    path = out / "u51" / "builds.json"
    path.chmod(0o644)
    assert minify([str(out)]) == 0
    assert path.stat().st_mode & 0o777 == 0o644


def test_a_missing_output_dir_fails(tmp_path, capsys):
    assert minify([str(tmp_path / "nope")]) == 1
    assert capsys.readouterr().out.startswith(ERROR)
    assert minify([]) == 2


def test_minified_sizes_writes_nothing(tmp_path):
    raw = datastore_bytes(DATA)
    out = site(tmp_path, {"u51/builds.json": raw})
    sizes = minified_sizes(out)
    assert (out / "u51" / "builds.json").read_bytes() == raw
    assert minify([str(out)]) == 0
    assert sizes == {"u51/builds.json": os.path.getsize(out / "u51" / "builds.json")}
