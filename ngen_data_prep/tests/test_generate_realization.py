"""Tests for generate_realization.py (synthetic UEB folders, no network, no ngen)."""
import json
import sys
from pathlib import Path

import geopandas as gpd
import netCDF4
import numpy as np
import pytest
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import generate_realization as gr  # noqa: E402

CONTROL = """UEBGrid Model Driver Test
./p.dat
./s.dat
./i.dat
./o.dat
./aggout.nc
./watershed.nc
watershed y x
{start}
{end}
{dt}
0
0
1 15 16
1 1
"""


def make_ueb(root, ids, start='2010 12 01 0.0', end='2011 01 31 23.0', dt='1'):
    """Create <root>/config/cat_config/ueb/<id>/control.dat for each id, plus outputs/ngen/<id>."""
    for i in ids:
        d = root / 'config/cat_config/ueb' / i
        d.mkdir(parents=True)
        (d / 'control.dat').write_text(CONTROL.format(start=start, end=end, dt=dt))
        (root / 'outputs/ngen' / i).mkdir(parents=True)
    return root / 'config/cat_config/ueb'


def make_forcing(path, ids, t0, hours, with_tminmax=True):
    t = t0 + 3600 * np.arange(hours)
    with netCDF4.Dataset(path, 'w') as d:
        d.createDimension('catchment-id', len(ids))
        d.createDimension('time', hours)
        d.createVariable('ids', str, ('catchment-id',))[:] = np.array(ids, dtype=object)
        d.createVariable('Time', 'i4', ('catchment-id', 'time'))[:] = np.tile(t, (len(ids), 1))
        for v in ['TMP_2maboveground'] + (['TMIN_2maboveground', 'TMAX_2maboveground']
                                           if with_tminmax else []):
            d.createVariable(v, 'f4', ('catchment-id', 'time'))[:] = 0


def run(root, *extra):
    (root / 'libbmiuebcxx.so').touch()
    argv = ['--ueb-lib', str(root / 'libbmiuebcxx.so'), '--forcing', str(root / 'f.nc'),
            '--ueb-dir', str(root / 'config/cat_config/ueb'),
            '--output-root', str(root / 'outputs/ngen'),
            '--output', str(root / 'real.json'), *extra]
    gr.main(argv)
    return json.loads((root / 'real.json').read_text())


def test_time_and_entries_come_from_control_dat(tmp_path):
    make_ueb(tmp_path, ['cat-1', 'cat-2'])
    real = run(tmp_path, '--no-check-forcing')
    assert real['time'] == {'start_time': '2010-12-01 00:00:00',
                            'end_time': '2011-01-31 23:00:00', 'output_interval': 3600}
    assert sorted(real['catchments']) == ['cat-1', 'cat-2']
    assert 'global' not in real


def test_block_content(tmp_path):
    make_ueb(tmp_path, ['cat-1'])
    real = run(tmp_path, '--no-check-forcing')
    params = real['catchments']['cat-1']['formulations'][0]['params']
    assert params['model_type_name'] == 'UEB' and params['uses_forcing_file'] is False
    assert params['init_config'].endswith('/cat-1/control.dat')
    assert params['library_file'].endswith('libbmiuebcxx.so')
    assert params['variables_names_map']['Tmin'] == 'TMIN_2maboveground'
    assert set(params['variables_names_map']) == {'Prec', 'Ta', 'Tmin', 'Tmax', 'qair', 'uebu2d',
                                                  'uebv2d', 'Qli', 'Qsi', 'AP'}
    assert real['catchments']['cat-1']['forcing']['provider'] == 'NetCDF'


def test_dt_in_seconds(tmp_path):
    make_ueb(tmp_path, ['cat-1'], dt='3')
    assert run(tmp_path, '--no-check-forcing')['time']['output_interval'] == 10800


def test_ids_filter_and_unknown_id(tmp_path):
    make_ueb(tmp_path, ['cat-1', 'cat-2'])
    assert list(run(tmp_path, '--no-check-forcing', '--ids', 'cat-2')['catchments']) == ['cat-2']
    with pytest.raises(SystemExit, match='No control.dat'):
        run(tmp_path, '--no-check-forcing', '--ids', 'cat-9')


def test_empty_folder_errors(tmp_path):
    (tmp_path / 'config/cat_config/ueb').mkdir(parents=True)
    with pytest.raises(SystemExit, match='build_ueb_config_grids'):
        run(tmp_path, '--no-check-forcing')


def test_different_times_across_catchments_error(tmp_path):
    make_ueb(tmp_path, ['cat-1'])
    d = tmp_path / 'config/cat_config/ueb/cat-2'
    d.mkdir()
    (d / 'control.dat').write_text(CONTROL.format(start='2010 12 01 0.0', end='2011 02 01 23.0',
                                                  dt='1'))
    with pytest.raises(SystemExit, match='different start/end/dt'):
        run(tmp_path, '--no-check-forcing')


def test_forcing_check_passes_and_flags_problems(tmp_path, capsys):
    make_ueb(tmp_path, ['cat-1'])
    t0 = 1291161600  # 2010-12-01 00:00 UTC
    make_forcing(tmp_path / 'f.nc', ['cat-1'], t0, 24 * 62)
    run(tmp_path)
    assert 'WARNING' not in capsys.readouterr().out
    # missing Tmin/Tmax, a catchment absent from the file, and too-short coverage
    make_forcing(tmp_path / 'f.nc', ['cat-9'], t0, 24, with_tminmax=False)
    run(tmp_path)
    out = capsys.readouterr().out
    assert 'lacks TMIN_2maboveground' in out
    assert 'not in the forcing file' in out
    assert 'outside the forcing coverage' in out


def test_missing_output_folders_warn(tmp_path, capsys):
    make_ueb(tmp_path, ['cat-1'])
    (tmp_path / 'outputs/ngen/cat-1').rmdir()
    run(tmp_path, '--no-check-forcing')
    assert 'missing under' in capsys.readouterr().out


def test_nexus_ids_from_gpkg(tmp_path, capsys):
    make_ueb(tmp_path, ['cat-1', 'cat-2'])
    gdf = gpd.GeoDataFrame({'divide_id': ['cat-1', 'cat-2', 'cat-3'],
                            'toid': ['nex-1', 'nex-1', 'nex-3']},
                           geometry=[box(0, 0, 1, 1), box(1, 0, 2, 1), box(2, 0, 3, 1)], crs=5070)
    gdf.to_file(tmp_path / 'c.gpkg', layer='divides', driver='GPKG')
    run(tmp_path, '--no-check-forcing', '--gpkg', str(tmp_path / 'c.gpkg'))
    out = capsys.readouterr().out
    assert '"cat-1,cat-2"' in out and '"nex-1"' in out and 'nex-3' not in out


def test_global_bmi_multi_with_id_template(tmp_path):
    make_ueb(tmp_path, ['cat-1', 'cat-2'])
    real = run(tmp_path, '--no-check-forcing', '--global')
    assert 'catchments' not in real
    glob = real['global']
    assert glob['forcing']['provider'] == 'NetCDF'
    (outer,) = glob['formulations']
    assert outer['name'] == 'bmi_multi'
    p = outer['params']
    # ngen reads these two with .at(), so a global bmi_multi without them fails to load
    assert p['model_type_name'] == 'bmi_multi' and p['main_output_variable'] == 'SWIT'
    assert p['output_variables'] == ['SWIT', 'SWE_kg_m2']
    (inner,) = p['modules']
    assert inner['name'] == 'bmi_c++'
    ip = inner['params']
    assert ip['model_type_name'] == 'UEB'
    assert ip['init_config'].endswith('/config/cat_config/ueb/{{id}}/control.dat')
    assert ip['output_variables'] == p['output_variables']
    assert set(ip['variables_names_map']) == set(gr.VARIABLES_NAMES_MAP)


def test_global_matches_per_catchment_module(tmp_path):
    make_ueb(tmp_path, ['cat-1'])
    per = run(tmp_path, '--no-check-forcing')
    glob = run(tmp_path, '--no-check-forcing', '--global')
    one = per['catchments']['cat-1']
    inner = glob['global']['formulations'][0]['params']['modules'][0]
    assert inner['params']['init_config'].replace('{{id}}', 'cat-1') == \
        one['formulations'][0]['params']['init_config']
    assert {k: v for k, v in inner['params'].items() if k != 'init_config'} == \
        {k: v for k, v in one['formulations'][0]['params'].items() if k != 'init_config'}
    assert glob['global']['forcing'] == one['forcing'] and glob['time'] == per['time']


def test_global_still_checks_ids(tmp_path):
    make_ueb(tmp_path, ['cat-1'])
    with pytest.raises(SystemExit, match='No control.dat'):
        run(tmp_path, '--no-check-forcing', '--global', '--ids', 'cat-9')


def make_gpkg(path):
    gdf = gpd.GeoDataFrame({'divide_id': ['cat-1', 'cat-2', 'cat-3'],
                            'toid': ['nex-1', 'nex-1', 'nex-3']},
                           geometry=[box(0, 0, 1, 1), box(1, 0, 2, 1), box(2, 0, 3, 1)], crs=5070)
    gdf.to_file(path, layer='divides', driver='GPKG')
    return path


def test_run_file_written_all(tmp_path):
    make_ueb(tmp_path, ['cat-1', 'cat-2', 'cat-3'])            # every catchment of the gpkg
    gpkg = make_gpkg(tmp_path / 'c.gpkg')
    run(tmp_path, '--no-check-forcing', '--gpkg', str(gpkg),
        '--run-file', str(tmp_path / 'ngen-run.json'))
    spec = json.loads((tmp_path / 'ngen-run.json').read_text())
    assert spec == {'schema_version': 1, 'realization': str(tmp_path / 'real.json'),
                    'catchment_data': str(gpkg), 'nexus_data': str(gpkg),
                    'catchments': 'all', 'nexus': 'all'}


def test_run_file_written_subset(tmp_path, capsys):
    make_ueb(tmp_path, ['cat-1', 'cat-2', 'cat-3'])
    gpkg = make_gpkg(tmp_path / 'c.gpkg')
    run(tmp_path, '--no-check-forcing', '--gpkg', str(gpkg), '--ids', 'cat-1,cat-2',
        '--run-file', str(tmp_path / 'ngen-run.json'))
    spec = json.loads((tmp_path / 'ngen-run.json').read_text())
    assert spec['catchments'] == ['cat-1', 'cat-2'] and spec['nexus'] == ['nex-1']
    out = capsys.readouterr().out
    assert f'"{",".join(spec["catchments"])}"' in out and f'"{",".join(spec["nexus"])}"' in out


def test_run_file_lists_catchments_when_folder_covers_part_of_gpkg(tmp_path):
    """Without --ids the realization covers the catchments found under --ueb-dir; when those are
    not all of the GeoPackage, "all" would make ngen run catchments that have no UEB files."""
    make_ueb(tmp_path, ['cat-1', 'cat-2'])
    gpkg = make_gpkg(tmp_path / 'c.gpkg')
    run(tmp_path, '--no-check-forcing', '--gpkg', str(gpkg),
        '--run-file', str(tmp_path / 'ngen-run.json'))
    spec = json.loads((tmp_path / 'ngen-run.json').read_text())
    assert spec['catchments'] == ['cat-1', 'cat-2'] and spec['nexus'] == ['nex-1']


def test_run_file_paths_kept_as_given(tmp_path, monkeypatch):
    make_ueb(tmp_path, ['cat-1'])
    make_gpkg(tmp_path / 'c.gpkg')
    monkeypatch.chdir(tmp_path)
    gr.main(['--ueb-lib', 'lib.so', '--forcing', 'f.nc', '--no-check-forcing',
             '--gpkg', 'c.gpkg', '--output', 'real.json', '--run-file', 'ngen-run.json'])
    spec = json.loads((tmp_path / 'ngen-run.json').read_text())
    assert spec['realization'] == 'real.json' and spec['catchment_data'] == 'c.gpkg'


def test_run_file_needs_gpkg(tmp_path):
    make_ueb(tmp_path, ['cat-1'])
    with pytest.raises(SystemExit, match='--run-file needs --gpkg'):
        run(tmp_path, '--no-check-forcing', '--run-file', str(tmp_path / 'ngen-run.json'))
    assert not (tmp_path / 'ngen-run.json').exists()


def test_no_run_file_by_default(tmp_path):
    make_ueb(tmp_path, ['cat-1'])
    run(tmp_path, '--no-check-forcing')
    assert not (tmp_path / 'ngen-run.json').exists()
