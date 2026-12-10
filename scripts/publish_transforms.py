#!/usr/bin/env python3
"""Publish-time transforms: what the deploy workflow changes in output/ right
before it checks and uploads the tree to GitHub Pages.

Minify: every output/<prefix>/builds.json is rewritten in place as compact JSON
(no indentation, no spaces after ',' and ':'). The committed copies stay
pretty-printed; only the published tree changes. It is lossless: the same
value, the same key order, and non-ASCII characters written the way the file
wrote them (DataStore writes them raw with ensure_ascii=False; a file that is
pure ASCII keeps its \\uXXXX escapes; a file mixing raw and escaped non-ASCII
would come out all raw, with the same value). Running it twice changes nothing.

Each file is written to a temporary file in the same directory and moved over
the original with os.replace, so a file is either fully minified or untouched.
The temporary name starts with a dot, which upload-pages-artifact never
publishes. A file that is not valid UTF-8 JSON is left as it is, and the run
exits 1 naming it, so the deploy stops.

Standard library only: the workflow runs it with the runner's python3, in
deploy_only mode too, where no Python is set up. tests/test_published_size.py
uses the same functions to project the published size of the committed tree.

usage: publish_transforms.py OUTPUT_DIR
"""
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

COMPACT = (",", ":")


class TransformError(Exception):
    """A file the transform refuses to rewrite; it is left unchanged."""


def published_json_files(out: Path) -> list:
    """Every builds.json one level below the output root (output/<prefix>/builds.json).
    Directories whose name starts with a dot are skipped: they are never published."""
    return sorted(p for p in Path(out).glob("*/builds.json") if not p.parent.name.startswith(".") and p.is_file())


def compact_json(raw: bytes, name: str = "builds.json") -> bytes:
    """The compact form of a JSON document, checked to hold the same value."""
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise TransformError(f"{name} is not valid UTF-8 JSON ({e}); left unchanged") from None
    # Keep the file's own encoding of non-ASCII text: a pure-ASCII file wrote it
    # as \uXXXX escapes (or has none, where both settings give the same bytes).
    ensure_ascii = raw.isascii()
    text = json.dumps(value, ensure_ascii=ensure_ascii, separators=COMPACT)
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError:   # a lone surrogate (from a \ud800 escape) cannot be raw UTF-8
        ensure_ascii = True
        text = json.dumps(value, ensure_ascii=True, separators=COMPACT)
        data = text.encode("utf-8")
    # The compact text must read back as the same value. Compared through the
    # serialiser rather than with ==, so a NaN (never equal to itself) passes.
    if json.dumps(json.loads(text), ensure_ascii=ensure_ascii, separators=COMPACT) != text:
        raise TransformError(f"{name}: the compact form does not read back as the same value; left unchanged")
    return data


def minify_file(path: Path) -> tuple:
    """Rewrite one JSON file in place as compact JSON. Returns (bytes before, bytes after)."""
    path = Path(path)
    raw = path.read_bytes()
    data = compact_json(raw, str(path))
    if data == raw:
        return len(raw), len(data)
    mode = stat.S_IMODE(path.stat().st_mode)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return len(raw), len(data)


def minified_sizes(out: Path) -> dict:
    """{path relative to out (posix): size after minify} for every file minify
    would rewrite, computed in memory without writing anything."""
    out = Path(out)
    return {p.relative_to(out).as_posix(): len(compact_json(p.read_bytes(), str(p)))
            for p in published_json_files(out)}


def minify_published(out: Path) -> int:
    """Minify every output/<prefix>/builds.json; returns the number of files refused."""
    out = Path(out)
    files = published_json_files(out)
    refused = before_total = after_total = 0
    for path in files:
        rel = path.relative_to(out).as_posix()
        try:
            before, after = minify_file(path)
        except (OSError, TransformError) as e:
            refused += 1
            print(f"::error title=Minify published builds.json::{e}")
            continue
        before_total += before
        after_total += after
        print(f"{rel}: {before:,} -> {after:,} bytes" + (" (already compact)" if before == after else ""))
    if not files:
        print(f"no */builds.json under {out}")
    print(f"minified {len(files) - refused} of {len(files)} builds.json: {before_total:,} -> {after_total:,} bytes"
          + (f"; {refused} refused, deploy stopped" if refused else ""))
    return refused


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    out = Path(args[0])
    if not out.is_dir():
        print(f"::error title=Minify published builds.json::{out} is not a directory")
        return 1
    return 1 if minify_published(out) else 0


if __name__ == "__main__":
    sys.exit(main())
