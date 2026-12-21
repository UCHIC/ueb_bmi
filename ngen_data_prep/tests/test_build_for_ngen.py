"""Cheap checks of scripts/build_for_ngen.sh (argument handling only; nothing is built)."""
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'build_for_ngen.sh'
pytestmark = pytest.mark.skipif(shutil.which('bash') is None, reason='needs bash')


def run(*args, env=None):
    return subprocess.run(['bash', str(SCRIPT), *args], capture_output=True, text=True, env=env)


def test_syntax():
    assert subprocess.run(['bash', '-n', str(SCRIPT)]).returncode == 0


def test_help():
    r = run('--help')
    assert r.returncode == 0
    assert 'PREFIX' in r.stdout and '--with-boost' in r.stdout


@pytest.mark.parametrize('args', [('--bogus',), ('--prefix',), ('a-b=1',), ('A-B=1',)])
def test_bad_arguments_fail_before_building(args, tmp_path):
    r = run(*args, env={'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path)})
    assert r.returncode != 0
    assert not (tmp_path / '.local').exists()  # stopped before creating the prefix


def test_missing_tools_are_named(tmp_path):
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    for tool in ('bash', 'dirname', 'sed', 'head', 'mkdir'):
        found = shutil.which(tool)
        if found:
            (bindir / tool).symlink_to(found)
    r = run('PREFIX=' + str(tmp_path / 'p'), env={'PATH': str(bindir), 'HOME': str(tmp_path)})
    assert r.returncode != 0
    assert 'missing:' in r.stderr and 'mpicxx' in r.stderr and 'gfortran' in r.stderr
