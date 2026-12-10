"""tests/exploration/ scripts are run as `python tests/exploration/<script>.py`
(pytest skips them: see pytest.ini). They must find the repo's src package from
any working directory, and importing one must not run it.

Each script is imported in a fresh isolated interpreter (-I: neither the working
directory nor PYTHONPATH is on sys.path, as with `python <script>` from outside
the repo) under a name other than __main__, so nothing calls ESO Logs. The
credentials are set empty as a second guard: load_dotenv does not override them.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = sorted((ROOT / "tests" / "exploration").glob("*.py"))
IMPORT = "import runpy, sys; runpy.run_path(sys.argv[1], run_name='exploration_import_check')"


def test_there_are_exploration_scripts():
    assert SCRIPTS


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_an_exploration_script_imports_src_from_outside_the_repo(script, tmp_path):
    env = dict(os.environ, ESOLOGS_ID="", ESOLOGS_SECRET="")
    result = subprocess.run([sys.executable, "-I", "-c", IMPORT, str(script)], cwd=tmp_path, env=env,
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]
