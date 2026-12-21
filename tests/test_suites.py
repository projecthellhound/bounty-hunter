import os
from pathlib import Path
import subprocess
import sys

import pytest

from conftest import collect_ignore


@pytest.mark.parametrize("script", collect_ignore)
def test_standalone(script, tmp_path):
    env = dict(os.environ, BEAST_HOME=str(tmp_path / "data"))
    subprocess.run(
        [sys.executable, str(Path(__file__).with_name(script))], env=env, check=True, timeout=90
    )
