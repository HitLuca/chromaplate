import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


@pytest.fixture
def run_script():
    """Run one of the pipeline scripts the way the CLI does (they import `common` as a sibling module)."""

    def run(script, *args):
        env = {**os.environ, "PYTHONPATH": str(SCRIPTS)}
        return subprocess.run([sys.executable, str(script), *map(str, args)],
                              cwd=ROOT, env=env, capture_output=True, text=True)

    return run
