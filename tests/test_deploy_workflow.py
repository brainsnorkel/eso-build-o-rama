"""The deploy workflow's builds.json safety net (.github/workflows/generate-builds.yml).

Two fixes are pinned here.

Backups stay out of the published tree. 'Create backup of builds.json' wrote
builds_backup_<time>.json into output/<update>/, and all of output/ is uploaded
to GitHub Pages, so every deploy published a full copy of builds.json. The
backup now goes to $RUNNER_TEMP/builds-json-backups, and both of its readers
look there: the recovery in 'Run build analysis for trial' after a failed scan,
and the scan's own fallback (DataStore.load_from_backup, told through
BUILDS_BACKUP_DIR).

A corrupt download reaches the restore step. GitHub runs run: steps with
bash -e, and 'Validate downloaded builds.json' ran python3 as a bare command: a
corrupt file ended the step with exit 1 before is_valid was written, the job
failed there, and 'Attempt restore from artifacts' never ran. python3 is now an
if condition that writes is_valid on both branches, and it reads the path from
argv instead of having it spliced into its source.

Two publishing steps are pinned too. "Minify published builds.json" runs
scripts/publish_transforms.py on output/ in every mode (no if:), after the
recovery artifact is uploaded and before the guard measures the tree, so the
guard's size check sees what is published. Both deploy steps set deploy-pages'
timeout to its maximum, 600000 ms. No step between the scan and the upload
puts files into an update's static/: the scan prunes it to what the update's
pages and builds.json use (src/eso_build_o_rama/static_prune.py), and the old
"Copy static assets to output" step re-added all 1,888 icons after that.

The workflow is read by a small parser for this file's layout (steps at six
spaces, their keys at eight, run: | literal blocks): PyYAML is not a project
dependency and tests.yml installs only requirements.txt. Where PyYAML is
installed, one test checks the parser against it. Run scripts are executed the
way GitHub runs them, bash -e <file>, with every ${{ }} replaced by a test
value; those tests skip where bash is missing.
"""
import functools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.eso_build_o_rama.data_store import BACKUP_DIR_ENV, DataStore  # noqa: E402

WORKFLOW = ROOT / ".github" / "workflows" / "generate-builds.yml"
JOB = "generate-trial"

VALIDATE = "Validate downloaded builds.json"
RESTORE = "Attempt restore from artifacts"
FAIL_AFTER_RESTORE = "Fail if validation failed and restore failed"
BACKUP = "Create backup of builds.json"
SCAN = "Run build analysis for trial"
PAGES_UPLOAD = "Upload artifact"
RECOVERY_UPLOAD = "Upload builds.json artifact for recovery"
MINIFY = "Minify published builds.json"
GUARD = "Check the site before deploy"
DEPLOYS = ("Deploy to GitHub Pages", "Deploy to GitHub Pages (retry)")
# actions/deploy-pages@v5 clamps its timeout input (milliseconds) to MAX_TIMEOUT
# in src/internal/deployment.js; GitHub Pages also stops a deployment at 10 minutes
DEPLOY_PAGES_MAX_TIMEOUT = 600_000

# The backup directory, as both steps that use it must define it
BACKUP_DIR = '"${RUNNER_TEMP}/builds-json-backups"'

# Test values for the ${{ }} expressions in the steps run here
VALUES = {
    "steps.update.outputs.update_dir": "output/u51",
    "steps.update.outputs.update_version": "u51",
    "steps.trial.outputs.trial_id": "14",
    "steps.download_builds.outputs.download_success": "true",
}

GOOD = json.dumps({"trials": {name: {"builds": []} for name in ("Rockgrove", "Cloudrest", "Sunspire")}})
CUT_OFF = GOOD[: len(GOOD) // 2]  # a download that stopped halfway


# --- Reading the workflow ---------------------------------------------------

STEP_ITEM = re.compile(r"^      - ([A-Za-z_][\w-]*):(.*)$")
STEP_KEY = re.compile(r"^        ([A-Za-z_][\w-]*):(.*)$")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _scalar(text: str) -> str:
    """A one-line scalar: plain, single-quoted, or double-quoted with only the
    escapes YAML shares with JSON (so json.loads reads it as YAML does)."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    if len(text) >= 2 and text[0] == text[-1] == '"':
        try:
            return json.loads(text)
        except ValueError:
            raise AssertionError(f"unsupported double-quoted scalar {text!r}") from None
    assert not text.startswith(('"', "|", ">", "[", "{", "&", "*", "!")), f"unsupported scalar {text!r}"
    return re.split(r"\s#", text, maxsplit=1)[0].rstrip()


def _block(lines: list, i: int) -> tuple:
    """The literal block scalar (run: |, clip chomping) whose lines start at
    lines[i], and the index of the first line after it."""
    indent, body = None, []
    while i < len(lines):
        line = lines[i]
        if line.strip():
            if indent is None:
                indent = _indent(line)
                assert indent > 8, f"line {i + 1}: a block must be indented past its key"
            elif _indent(line) < indent:
                break
        body.append(line)
        i += 1
    assert indent is not None, "empty run: block"
    while body and not body[-1].strip() and len(body[-1]) <= indent:
        body.pop()  # trailing empty lines are not part of the value
    return "\n".join(line[indent:] for line in body) + "\n", i


def parse_steps(text: str) -> list:
    """The generate-trial job's steps, one dict per step with the file's keys:
    run: | blocks as the script text GitHub runs, env:/with: as dicts of
    strings. Fails on any line it does not expect rather than skip it."""
    lines = text.split("\n")
    i = lines.index("    steps:", lines.index(f"  {JOB}:")) + 1
    steps = []
    while i < len(lines):
        line = lines[i]
        if not line.strip() or (line.lstrip().startswith("#") and _indent(line) <= 8):
            i += 1
            continue
        assert _indent(line) >= 6, f"line {i + 1}: the job has keys after steps: (update this parser)"
        match = STEP_ITEM.match(line)
        if match:
            steps.append({})
        else:
            match = STEP_KEY.match(line)
            assert match and steps, f"line {i + 1}: unexpected layout: {line!r}"
        key, rest = match.group(1), match.group(2).strip()
        assert key not in steps[-1], f"line {i + 1}: {key} twice in one step"
        i += 1
        if rest == "|":
            steps[-1][key], i = _block(lines, i)
        elif rest == "":
            mapping = {}
            while i < len(lines) and (not lines[i].strip() or _indent(lines[i]) > 8):
                entry = lines[i].strip()
                if entry and not entry.startswith("#"):
                    assert _indent(lines[i]) == 10, f"line {i + 1}: nested deeper than an env:/with: entry"
                    name, colon, value = entry.partition(":")
                    assert colon, f"line {i + 1}: not a key: value entry"
                    mapping[name] = _scalar(value)
                i += 1
            steps[-1][key] = mapping
        else:
            steps[-1][key] = _scalar(rest)
    return steps


@functools.lru_cache(maxsize=None)
def steps() -> tuple:
    return tuple(parse_steps(WORKFLOW.read_text(encoding="utf-8")))


def step(name: str) -> dict:
    found = [s for s in steps() if s.get("name") == name]
    assert len(found) == 1, f"expected one step named {name!r}, found {len(found)}"
    return found[0]


HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1")


def heredocs(script: str) -> list:
    """(opening line, body lines, closing line) for each heredoc in a script.
    Its delimiter must stand alone in column 0, or bash never ends it."""
    lines = script.split("\n")
    found, i = [], 0
    while i < len(lines):
        match = None if lines[i].lstrip().startswith("#") else HEREDOC.search(lines[i])
        if not match:
            i += 1
            continue
        delimiter = match.group(2)
        assert delimiter in lines[i + 1:], f"heredoc {lines[i]!r} never ends: no {delimiter} line in column 0"
        end = lines.index(delimiter, i + 1)
        found.append((i, lines[i + 1:end], end))
        i = end + 1
    return found


def test_parser_matches_pyyaml():
    """The parser reads the file as a YAML parser does (where PyYAML exists)."""
    yaml = pytest.importorskip(
        "yaml", reason="PyYAML is not installed (not a project dependency): parser not cross-checked")
    loaded = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"][JOB]["steps"]

    def text(value):
        return str(value).lower() if isinstance(value, bool) else str(value)

    assert [s.get("name") for s in steps()] == [s.get("name") for s in loaded]
    for mine, theirs in zip(steps(), loaded):
        expected = {key: {k: text(v) for k, v in value.items()} if isinstance(value, dict) else text(value)
                    for key, value in theirs.items()}
        assert mine == expected, theirs.get("name")


# --- Running a step as GitHub does ------------------------------------------

BASH = shutil.which("bash")
needs_bash = pytest.mark.skipif(BASH is None or os.name == "nt",
                                reason="bash is not installed: the workflow's run scripts cannot be executed")
EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}")


def render(script: str, values: dict) -> str:
    """The script as GitHub hands it to bash: every ${{ }} replaced by its value."""
    def value(match):
        expression = match.group(1).strip()
        assert expression in values, f"no test value for ${{{{ {expression} }}}}"
        return values[expression]
    return EXPRESSION.sub(value, script)


class Runner:
    """A runner in miniature: the checkout (workspace), RUNNER_TEMP (its name
    has a space, so an unquoted path breaks), a fresh GITHUB_OUTPUT per step,
    and a PATH whose python3 is the interpreter running the tests."""

    def __init__(self, root: Path):
        self.root = root
        self.workspace = root / "workspace"
        self.temp = root / "runner temp"
        self.bin = root / "bin"
        for path in (self.workspace, self.temp, self.bin):
            path.mkdir()
        self.command("python3", f'exec {shlex.quote(sys.executable)} "$@"')

    def command(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)

    def run(self, name: str, values: dict = None, env: dict = None):
        """Run a step's script with bash -e; returns the process and GITHUB_OUTPUT."""
        script = self.root / "step.sh"
        script.write_text(render(step(name)["run"], {**VALUES, **(values or {})}), encoding="utf-8")
        output = self.root / "github_output"
        output.write_text("", encoding="utf-8")
        environ = {k: v for k, v in os.environ.items() if k not in ("BASH_ENV", "ENV", BACKUP_DIR_ENV)}
        environ.update(env or {})
        environ.update(GITHUB_OUTPUT=str(output), RUNNER_TEMP=str(self.temp),
                       PATH=os.pathsep.join((str(self.bin), os.environ.get("PATH", ""))))
        proc = subprocess.run([BASH, "-e", str(script)], cwd=self.workspace, env=environ, capture_output=True,
                              encoding="utf-8", errors="replace", timeout=60)
        return proc, output.read_text(encoding="utf-8")

    def published(self) -> list:
        """Every file under output/, all of which the deploy uploads to GitHub Pages."""
        return sorted(p.relative_to(self.workspace).as_posix()
                      for p in (self.workspace / "output").rglob("*") if p.is_file())


@pytest.fixture
def runner(tmp_path):
    return Runner(tmp_path)


@needs_bash
def test_every_run_script_parses(tmp_path):
    """bash -n on every step: a syntax error fails here. bash 4 and later also
    warn about a heredoc whose EOF is not in column 0, which fails here too;
    macOS's bash 3.2 does not, so the next test checks that without bash."""
    script = tmp_path / "step.sh"
    problems = []
    for s in steps():
        if "run" not in s:
            continue
        script.write_text(EXPRESSION.sub("x", s["run"]), encoding="utf-8")
        proc = subprocess.run([BASH, "-n", str(script)], capture_output=True, encoding="utf-8", errors="replace",
                              timeout=60)
        if proc.returncode or proc.stderr:
            problems.append(f"{s['name']}: {proc.stderr.strip()}")
    assert not problems, problems


def test_every_heredoc_ends_in_column_0():
    """Every heredoc in every step ends with its delimiter alone in column 0.
    An indented EOF never ends the heredoc: bash reads the rest of the script
    into it, and bash 3.2's bash -n says nothing unless that leaves the syntax
    broken (an if with no fi)."""
    problems, found = [], 0
    for s in steps():
        try:
            found += len(heredocs(s.get("run", "")))
        except AssertionError as error:
            problems.append(f"{s['name']}: {str(error).splitlines()[0]}")
    assert not problems, problems
    assert found, "no heredocs found in the workflow: update this test"


# --- Validate downloaded builds.json (a corrupt download reaches the restore step)

def test_validate_step_runs_python_as_an_if_condition_writing_is_valid_both_ways():
    script = step(VALIDATE)["run"]
    lines = script.split("\n")
    docs = heredocs(script)
    in_heredoc = {n for opening, body, closing in docs for n in range(opening + 1, closing + 1)}
    calls = [n for n, line in enumerate(lines)
             if n not in in_heredoc and not line.lstrip().startswith("#")
             and re.search(r"(^|[\s;&|(!])python3?\b", line)]
    assert len(calls) == 1, [lines[n] for n in calls]
    call = calls[0]
    # A bare command that fails ends a bash -e script; an if condition does not
    assert re.match(r"if python3? ", lines[call]), lines[call]
    closing = next(c for opening, body, c in docs if opening == call)
    rest = lines[closing + 1:]
    assert rest[0] == "then" and "else" in rest and "fi" in rest, rest[:3]
    then_branch, else_branch = rest[1:rest.index("else")], rest[rest.index("else") + 1:rest.index("fi")]

    def writes(branch, value):
        return any(re.fullmatch(rf'\s*echo "is_valid={value}" >> "?\$\{{?GITHUB_OUTPUT\}}?"?', line)
                   for line in branch)

    assert writes(then_branch, "true"), then_branch
    assert writes(else_branch, "false"), else_branch


def test_validate_step_keeps_expressions_out_of_the_python_source():
    docs = heredocs(step(VALIDATE)["run"])
    assert docs, "the validation's Python is no longer a heredoc: update this test"
    for opening, body, closing in docs:
        source = "\n".join(body)
        assert "${{" not in source, "pass values to Python as arguments, not as ${{ }} in its source"
        assert "sys.argv[1]" in source


@needs_bash
@pytest.mark.parametrize("content, values, exit_code, is_valid", [
    pytest.param(GOOD, {}, 0, "true", id="valid"),
    pytest.param(CUT_OFF, {}, 0, "false", id="corrupt"),
    pytest.param("", {}, 0, "false", id="empty"),
    pytest.param('["trials"]', {}, 0, "false", id="not-an-object"),
    pytest.param('{"trials": ["Rockgrove"]}', {}, 0, "false", id="trials-not-an-object"),
    # The path reaches Python as an argument: a quote in it cannot break the source
    pytest.param(GOOD, {"steps.update.outputs.update_dir": "output/u'51"}, 0, "true", id="quote-in-path"),
    pytest.param(None, {"steps.download_builds.outputs.download_success": "false"}, 0, "false",
                 id="download-failed"),
    # Reported as downloaded but not there: the step's own fail-closed branch, unchanged
    pytest.param(None, {}, 1, "false", id="missing"),
])
def test_validate_step_under_bash_e(runner, content, values, exit_code, is_valid):
    """A file that fails validation ends the step with exit 0 and is_valid=false,
    which is what lets 'Attempt restore from artifacts' run."""
    update = runner.workspace / {**VALUES, **values}["steps.update.outputs.update_dir"]
    update.mkdir(parents=True)
    if content is not None:
        (update / "builds.json").write_text(content, encoding="utf-8")
    proc, output = runner.run(VALIDATE, values)
    assert proc.returncode == exit_code, proc.stdout + proc.stderr
    assert output == f"is_valid={is_valid}\n", proc.stdout + proc.stderr


@needs_bash
def test_a_corrupt_download_reaches_the_restore_step(runner):
    """A download cut off halfway ends the validate step with exit 0 and
    is_valid=false (the old step exited 1 here). The restore step's if: names
    no status function, so GitHub adds success(), which that exit 0 keeps
    true, and it runs on is_valid != 'true'. If the restore fails too, 'Fail if
    validation failed and restore failed' stops the run before the scan. The
    conditions are checked as text, not evaluated."""
    update = runner.workspace / VALUES["steps.update.outputs.update_dir"]
    update.mkdir(parents=True)
    (update / "builds.json").write_text(CUT_OFF, encoding="utf-8")
    proc, output = runner.run(VALIDATE)
    assert (proc.returncode, output) == (0, "is_valid=false\n"), proc.stdout + proc.stderr

    names = [s.get("name") for s in steps()]
    assert names.index(VALIDATE) < names.index(RESTORE) < names.index(FAIL_AFTER_RESTORE) < names.index(SCAN)
    assert step(VALIDATE)["id"] == "validate_download"
    for name in (RESTORE, FAIL_AFTER_RESTORE):
        condition = step(name)["if"]
        # No status function, so GitHub adds success(): every earlier step must have passed
        assert not re.search(r"\b(always|failure|cancelled|success)\(\)", condition), condition
        assert "steps.validate_download.outputs.is_valid != 'true'" in condition, condition


# --- Create backup of builds.json (backups stay out of the published tree)

BACKUP_REF = re.compile(r'"?\$\{?(\w+)\}?"?/builds_backup_')
BACKUP_DEF = re.compile(r"^\s*(?:export\s+)?BUILDS_BACKUP_DIR=(.*)$", re.M)


def test_backups_are_written_and_read_outside_the_published_tree():
    # Everything under output/ is uploaded to GitHub Pages
    assert step(PAGES_UPLOAD)["with"]["path"] == "output", "the Pages artifact changed: update this test"
    users = {}
    for s in steps():
        code = "\n".join(line for line in s.get("run", "").split("\n") if not line.lstrip().startswith("#"))
        if "builds_backup" not in code:
            continue
        # Every backup path is under $BUILDS_BACKUP_DIR (never UPDATE_DIR or output/) ...
        refs = BACKUP_REF.findall(code)
        assert len(refs) == code.count("builds_backup"), f"{s['name']}: a backup path not under a variable"
        assert set(refs) == {"BUILDS_BACKUP_DIR"}, f"{s['name']}: backups under {set(refs)}"
        # ... which the step sets itself, to the runner's scratch space
        users[s["name"]] = BACKUP_DEF.findall(code)
    assert set(users) == {BACKUP, SCAN}, f"backups are used by {sorted(users)}: check where each reads them"
    for name, definitions in users.items():
        assert definitions == [BACKUP_DIR], f"{name}: BUILDS_BACKUP_DIR={definitions}, expected {BACKUP_DIR}"
    # The backup is taken before the scan can change builds.json
    names = [s.get("name") for s in steps()]
    assert names.index(BACKUP) < names.index(SCAN), "the backup step must come before the scan"
    # The scan inherits it, so its own fallback (DataStore.load_from_backup) looks there too
    assert re.search(r"^export BUILDS_BACKUP_DIR=", step(SCAN)["run"], re.M)
    assert BACKUP_DIR_ENV == "BUILDS_BACKUP_DIR"


HALF_WRITTEN = '{"trials": {'
FAILING_SCAN = (
    "# Stands in for the scan: notes where it was told the backups are, leaves a\n"
    "# half-written builds.json behind and fails.\n"
    'printf %s "${BUILDS_BACKUP_DIR-unset}" > "$SCAN_RECORD"\n'
    f"printf %s {shlex.quote(HALF_WRITTEN)} > output/u51/builds.json\n"
    "exit 1"
)


@needs_bash
def test_backup_goes_to_runner_temp_and_a_failed_scan_restores_it(runner, tmp_path):
    update = runner.workspace / "output" / "u51"
    update.mkdir(parents=True)
    (update / "builds.json").write_text(GOOD, encoding="utf-8")

    proc, _ = runner.run(BACKUP)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert runner.published() == ["output/u51/builds.json"]
    backup_dir = runner.temp / "builds-json-backups"
    backups = list(backup_dir.glob("builds_backup_*.json"))
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == GOOD

    record = tmp_path / "scan-env"
    runner.command("python", FAILING_SCAN)
    proc, _ = runner.run(SCAN, env={"SCAN_RECORD": str(record)})
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert f"Restoring from backup: {backups[0]}" in proc.stdout
    assert (update / "builds.json").read_text(encoding="utf-8") == GOOD
    assert record.read_text(encoding="utf-8") == str(backup_dir)
    assert runner.published() == ["output/u51/builds.json"]


@needs_bash
def test_a_failed_scan_never_restores_a_backup_from_output(runner, tmp_path):
    """A builds_backup file under output/, where the step used to write them, is never restored."""
    update = runner.workspace / "output" / "u51"
    update.mkdir(parents=True)
    (update / "builds.json").write_text(GOOD, encoding="utf-8")
    stale = json.dumps({"trials": {"Stale": {"builds": []}}})
    (update / "builds_backup_20991231_235959.json").write_text(stale, encoding="utf-8")

    runner.command("python", FAILING_SCAN)
    proc, _ = runner.run(SCAN, env={"SCAN_RECORD": str(tmp_path / "scan-env")})
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "No backup available for recovery" in proc.stdout
    assert (update / "builds.json").read_text(encoding="utf-8") == HALF_WRITTEN


# --- The scan's own fallback reads the same place ----------------------------

def _corrupt_update(tmp_path: Path) -> Path:
    update = tmp_path / "output" / "u51"
    update.mkdir(parents=True)
    (update / "builds.json").write_text(CUT_OFF, encoding="utf-8")
    return update


def test_store_fallback_reads_backups_from_builds_backup_dir(tmp_path, monkeypatch):
    update = _corrupt_update(tmp_path)
    stale = json.dumps({"trials": {"Stale": {"builds": []}}})
    (update / "builds_backup_20991231_235959.json").write_text(stale, encoding="utf-8")
    backups = tmp_path / "runner temp" / "builds-json-backups"
    backups.mkdir(parents=True)
    (backups / "builds_backup_20261210_082121.json").write_text(GOOD, encoding="utf-8")
    monkeypatch.setenv(BACKUP_DIR_ENV, str(backups))

    store = DataStore(builds_file=str(update / "builds.json"))
    store.save_trial_builds("Kyne's Aegis", [], "u51")
    saved = json.loads((update / "builds.json").read_text(encoding="utf-8"))
    assert set(saved["trials"]) == {"Rockgrove", "Cloudrest", "Sunspire", "Kyne's Aegis"}


def test_store_fallback_without_builds_backup_dir_looks_next_to_builds_json(tmp_path, monkeypatch):
    monkeypatch.delenv(BACKUP_DIR_ENV, raising=False)
    update = _corrupt_update(tmp_path)
    (update / "builds_backup_20261210_082121.json").write_text(GOOD, encoding="utf-8")
    data = DataStore(builds_file=str(update / "builds.json")).load_from_backup()
    assert set(data["trials"]) == {"Rockgrove", "Cloudrest", "Sunspire"}


# --- Publishing: minified builds.json, and the deploy timeout ----------------

def test_published_builds_json_is_minified_in_every_mode_before_the_guard():
    minify = step(MINIFY)
    # No if:, so a deploy_only run publishes minified JSON too
    assert "if" not in minify and "continue-on-error" not in minify, minify
    assert minify["run"].strip() == "python3 scripts/publish_transforms.py output"
    names = [s.get("name") for s in steps()]
    # After the recovery artifact (which keeps the scan's own copy), before the
    # guard (which measures what is published) and the Pages upload
    assert names.index(RECOVERY_UPLOAD) < names.index(MINIFY) < names.index(GUARD) < names.index(PAGES_UPLOAD)
    assert "if" not in step(GUARD)
    assert step(GUARD)["run"].startswith("python3 scripts/predeploy_guard.py output ")
    assert step(PAGES_UPLOAD)["with"]["path"] == "output", "the Pages artifact changed: update this test"


@needs_bash
def test_the_minify_step_minifies_every_update_and_stops_on_a_bad_file(runner):
    scripts = runner.workspace / "scripts"
    scripts.mkdir()
    shutil.copy2(ROOT / "scripts" / "publish_transforms.py", scripts / "publish_transforms.py")
    data = json.loads(GOOD)
    for prefix in ("u48", "u51"):
        update = runner.workspace / "output" / prefix
        update.mkdir(parents=True)
        (update / "builds.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    proc, _ = runner.run(MINIFY)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for prefix in ("u48", "u51"):
        published = (runner.workspace / "output" / prefix / "builds.json").read_text(encoding="utf-8")
        assert published == json.dumps(data, separators=(",", ":")), prefix
    assert runner.published() == ["output/u48/builds.json", "output/u51/builds.json"]

    (runner.workspace / "output" / "u48" / "builds.json").write_text(CUT_OFF, encoding="utf-8")
    proc, _ = runner.run(MINIFY)
    assert proc.returncode == 1, proc.stdout + proc.stderr   # bash -e: the run stops before the deploy
    assert (runner.workspace / "output" / "u48" / "builds.json").read_text(encoding="utf-8") == CUT_OFF


def test_both_deploy_steps_set_the_longest_timeout_deploy_pages_allows():
    """The re-render deploy of run 48637587688 spent 563 s of the default 600 s.
    600000 is already the most deploy-pages@v5 accepts (a larger value is cut
    back to it with a warning), so it is set explicitly on both attempts and a
    larger value, which would only look like more headroom, fails here."""
    for name in DEPLOYS:
        deploy = step(name)
        assert deploy["uses"] == "actions/deploy-pages@v5", "deploy-pages changed: recheck its MAX_TIMEOUT"
        assert int(deploy["with"]["timeout"]) == DEPLOY_PAGES_MAX_TIMEOUT, name


def test_no_step_after_the_scan_puts_static_files_into_the_update():
    """Comment lines aside, no run script between the scan and the upload
    mentions static: the scan's static prune is the last word on what an
    update's static/ publishes."""
    names = [s.get("name") for s in steps()]
    between = steps()[names.index(SCAN) + 1: names.index(PAGES_UPLOAD)]
    assert len(between) >= 5, names
    for s in between:
        code = "\n".join(line for line in s.get("run", "").splitlines() if not line.strip().startswith("#"))
        assert "static" not in code, s.get("name")
