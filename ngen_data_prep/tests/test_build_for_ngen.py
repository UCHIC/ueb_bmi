"""Cheap checks of scripts/build_for_ngen.sh (argument handling; nothing is built), plus an opt-in
check of an installed prefix (UEB_PREFIX)."""
import os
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


def _pkg_config(*args):
    prefix = Path(os.environ['UEB_PREFIX'])
    return subprocess.run(['pkg-config', *args, 'uebcxx'], capture_output=True, text=True,
                          env=dict(os.environ, PKG_CONFIG_PATH=str(prefix / 'lib/pkgconfig')),
                          check=True).stdout


@pytest.mark.skipif(not os.environ.get('UEB_PREFIX') or shutil.which('pkg-config') is None,
                    reason='set UEB_PREFIX to an installed UEB (needs pkg-config) to run this')
def test_installed_pc_names_every_header_and_library_folder():
    """pymt_ueb finds the headers' includes (Boost) and links -lboost_serialization through
    uebcxx.pc, so it must name Boost's include and library folders too."""
    out = _pkg_config('--cflags')
    dirs = [Path(t[2:]) for t in out.split() if t.startswith('-I')]
    assert any((d / 'bmi_ueb.hxx').is_file() for d in dirs), out
    assert any((d / 'boost/serialization/access.hpp').is_file() for d in dirs), out
    out = _pkg_config('--libs-only-L')
    dirs = [Path(t[2:]) for t in out.split() if t.startswith('-L')]
    assert any((d / 'libbmiuebcxx.so').is_file() for d in dirs), out
    assert any(list(d.glob('libboost_serialization.so*')) for d in dirs), out


@pytest.mark.skipif(not os.environ.get('UEB_PREFIX'),
                    reason='set UEB_PREFIX to an installed UEB to run this')
def test_installed_bmi_hxx_has_virtual_destructor():
    """ngen's bmi.hxx has a virtual destructor (bmi-cxx 7c9a1d0, after v2.0.2), which adds vtable
    slots: a UEB built against plain v2.0.2 gets ngen's calls in the wrong methods."""
    text = (Path(os.environ['UEB_PREFIX']) / 'include' / 'bmi.hxx').read_text()
    assert 'virtual ~Bmi()' in text


def test_default_bmicxx_ref_is_ngens_pin():
    """The default bmi-cxx is ngen's pin, not plain v2.0.2: without its virtual destructor the
    vtables differ and ngen's BMI calls land in the wrong UEB methods (crash in GetValue)."""
    text = SCRIPT.read_text()
    assert 'BMICXX_REF=${BMICXX_REF:-7c9a1d07bfb566027df337bbf83051da7fac4004}' in text
