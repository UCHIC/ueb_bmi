"""Tests for ueb_ngen_prep.py (command assembly and failure handling; steps are not executed)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ueb_ngen_prep as prep  # noqa: E402

BASE = ['--gpkg', 'c.gpkg', '--forcing', 'forcings/f.nc', '--ueb-lib', '/x/lib.so',
        '--start', '2010-12-01', '--end', '2011-01-31T23']


def cmds(*extra):
    args, unknown = prep.parse_args(BASE + list(extra))
    return dict(prep.build_commands(args, unknown))


def flag(cmd, name):
    return cmd[cmd.index(name) + 1]


def test_three_steps_in_order():
    args, unknown = prep.parse_args(BASE)
    names = [n for n, _ in prep.build_commands(args, unknown)]
    assert [n.split()[0] for n in names] == ['1/3', '2/3', '3/3']


def test_time_range_shared_and_forcing_chained():
    c = cmds('--dt', '3')
    s1, s2, s3 = c['1/3 build UEB files'], c['2/3 add daily Tmin/Tmax'], c['3/3 write realization']
    assert flag(s1, '--start') == '2010-12-01' and flag(s1, '--end') == '2011-01-31T23'
    assert flag(s1, '--dt') == '3'
    assert flag(s2, '--output') == str(Path('forcings/f_tminmax.nc'))
    assert flag(s3, '--forcing') == str(Path('forcings/f_tminmax.nc'))  # realization uses new file
    assert flag(s3, '--ueb-lib') == '/x/lib.so' and flag(s3, '--gpkg') == 'c.gpkg'


def test_skip_tminmax_uses_original_forcing():
    c = cmds('--skip-tminmax')
    assert '2/3 add daily Tmin/Tmax' not in c
    assert flag(c['3/3 write realization'], '--forcing') == 'forcings/f.nc'


def test_ids_split_for_builder_kept_for_realization():
    c = cmds('--ids', 'cat-1,cat-2')
    s1 = c['1/3 build UEB files']
    i = s1.index('--ids')
    assert s1[i + 1:i + 3] == ['cat-1', 'cat-2']
    assert flag(c['3/3 write realization'], '--ids') == 'cat-1,cat-2'


def test_grids_overwrite_and_unknown_options_forwarded():
    c = cmds('--grid', 'LAI=a.tif', '--grid', 'cc=b.tif', '--overwrite', '--irad', '1',
             '--layer', 'divides')
    s1 = c['1/3 build UEB files']
    assert s1.count('--grid') == 2 and '--overwrite' in s1
    assert flag(s1, '--irad') == '1'  # unknown to the wrapper -> builder
    assert '--overwrite' in c['2/3 add daily Tmin/Tmax']
    assert flag(c['3/3 write realization'], '--layer') == 'divides'


def test_day_utc_offset_only_affects_tminmax():
    c = cmds('--day-utc-offset', '-7')
    assert flag(c['2/3 add daily Tmin/Tmax'], '--utc-offset') == '-7'
    assert '--utc-offset' not in c['1/3 build UEB files']


def test_stops_at_first_failure(monkeypatch):
    calls = []

    def fake_call(cmd):
        calls.append(Path(cmd[1]).name)
        return 2 if len(calls) == 2 else 0

    monkeypatch.setattr(prep.subprocess, 'call', fake_call)
    with pytest.raises(SystemExit, match='later steps were not run'):
        prep.main(BASE)
    assert calls == ['build_ueb_config_grids.py', 'add_daily_temperature.py']


def test_global_only_passed_to_realization():
    c = cmds('--global')
    assert '--global' in c['3/3 write realization']
    assert '--global' not in c['1/3 build UEB files']
    assert '--global' not in c['2/3 add daily Tmin/Tmax']
    assert '--global' not in cmds()['3/3 write realization']


def test_prep_passes_run_file():
    step3 = cmds()['3/3 write realization']
    assert flag(step3, '--run-file') == 'ngen-run.json'
    step3 = cmds('--run-file', 'runs/r.json')['3/3 write realization']
    assert flag(step3, '--run-file') == 'runs/r.json'
    assert '--run-file' not in cmds()['1/3 build UEB files']
