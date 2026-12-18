"""Tests for add_daily_temperature.py (synthetic forcing files, no network)."""
import sys
from pathlib import Path

import netCDF4
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import add_daily_temperature as adt  # noqa: E402

T0 = 1285891200  # 2010-10-01 00:00 UTC


def make_forcing(path, hours=72, start=T0, nan_at=None, dims=('catchment-id', 'time'), time_1d=False):
    """Two catchments; catchment 0 temperature is 270 + hour-of-day, catchment 1 is 10 K warmer."""
    t = start + 3600 * np.arange(hours)
    temp = np.stack([270.0 + ((t % 86400) // 3600), 280.0 + ((t % 86400) // 3600)]).astype('float32')
    if nan_at is not None:
        temp[0, nan_at] = np.nan
    with netCDF4.Dataset(path, 'w') as d:
        d.createDimension(dims[0], 2 if dims[0] == 'catchment-id' else hours)
        d.createDimension(dims[1], hours if dims[1] == 'time' else 2)
        if dims[0] == 'time':
            temp = temp.T
        v = d.createVariable('TMP_2maboveground', 'f4', dims, fill_value=np.float32('nan'))
        v.units = 'K'
        v[:] = temp
        tv = d.createVariable('Time', 'i4', ('time',) if time_1d else dims)
        tv[:] = t if time_1d else (np.tile(t, (2, 1)) if dims[0] == 'catchment-id' else np.tile(t[:, None], (1, 2)))
        d.createVariable('precip_rate', 'f4', dims)[:] = 1.0
    return path


def read(path, name):
    with netCDF4.Dataset(path) as d:
        return np.ma.filled(d[name][:], np.nan)


def test_daily_min_max_values(tmp_path):
    src = make_forcing(tmp_path / 'f.nc')
    out = tmp_path / 'o.nc'
    assert adt.add_daily_temperature(src, out) == 0
    tmin, tmax = read(out, adt.TMIN_NAME), read(out, adt.TMAX_NAME)
    assert tmin.shape == (2, 72)
    # Hour-of-day ramp 0..23 each day -> min 270, max 293 for catchment 0, +10 for catchment 1.
    assert np.all(tmin[0] == 270) and np.all(tmax[0] == 293)
    assert np.all(tmin[1] == 280) and np.all(tmax[1] == 303)


def test_units_and_other_variables_preserved_and_input_untouched(tmp_path):
    src = make_forcing(tmp_path / 'f.nc')
    before = src.read_bytes()
    out = tmp_path / 'o.nc'
    adt.add_daily_temperature(src, out)
    assert src.read_bytes() == before
    with netCDF4.Dataset(out) as d:
        assert d[adt.TMIN_NAME].units == 'K' and d[adt.TMAX_NAME].units == 'K'
        assert d[adt.TMIN_NAME].dimensions == ('catchment-id', 'time')
        assert 'precip_rate' in d.variables and 'Time' in d.variables
    assert np.array_equal(read(out, 'TMP_2maboveground'), read(src, 'TMP_2maboveground'))


def test_utc_offset_moves_day_boundary(tmp_path):
    src = make_forcing(tmp_path / 'f.nc')
    out = tmp_path / 'o.nc'
    adt.add_daily_temperature(src, out, utc_offset_hours=-7)
    tmin = read(out, adt.TMIN_NAME)[0]
    # Local midnight is 07 UTC: the first 7 h are a partial day (hours 0..6 -> min 270, max 276).
    assert tmin[0] == 270 and read(out, adt.TMAX_NAME)[0][0] == 276
    # Next local day runs 07 UTC..06 UTC: min is hour 0 of the second UTC day (270), max is 23 h (293).
    assert read(out, adt.TMAX_NAME)[0][7] == 293


def test_partial_days_are_counted(tmp_path):
    src = make_forcing(tmp_path / 'f.nc', hours=60)  # 2.5 days
    assert adt.add_daily_temperature(src, tmp_path / 'o.nc') == 1


def test_nan_hours_ignored_but_all_nan_day_errors(tmp_path):
    src = make_forcing(tmp_path / 'f.nc', nan_at=5)
    adt.add_daily_temperature(src, tmp_path / 'o.nc')
    assert np.all(read(tmp_path / 'o.nc', adt.TMIN_NAME)[0][:24] == 270)
    src2 = make_forcing(tmp_path / 'g.nc', nan_at=slice(0, 24))
    with pytest.raises(ValueError, match='no valid'):
        adt.add_daily_temperature(src2, tmp_path / 'o2.nc')


def test_refuses_overwrite_and_same_path(tmp_path):
    src = make_forcing(tmp_path / 'f.nc')
    out = tmp_path / 'o.nc'
    adt.add_daily_temperature(src, out)
    with pytest.raises(FileExistsError):
        adt.add_daily_temperature(src, out)
    adt.add_daily_temperature(src, out, overwrite=True)
    with pytest.raises(ValueError, match='must differ'):
        adt.add_daily_temperature(src, src, overwrite=True)


def test_missing_variable_and_existing_output_variable(tmp_path):
    src = make_forcing(tmp_path / 'f.nc')
    with pytest.raises(ValueError, match='not in'):
        adt.add_daily_temperature(src, tmp_path / 'o.nc', temperature_var='nope')
    out = tmp_path / 'o.nc'
    adt.add_daily_temperature(src, out)
    with pytest.raises(ValueError, match='already has'):
        adt.add_daily_temperature(out, tmp_path / 'o2.nc')


def test_time_major_layout_and_1d_time(tmp_path):
    src = make_forcing(tmp_path / 'f.nc', dims=('time', 'catchment-id'), time_1d=True)
    out = tmp_path / 'o.nc'
    adt.add_daily_temperature(src, out)
    tmin = read(out, adt.TMIN_NAME)
    assert tmin.shape == (72, 2) and np.all(tmin[:, 0] == 270) and np.all(tmin[:, 1] == 280)


def test_non_increasing_time_rejected():
    with pytest.raises(ValueError, match='increasing'):
        adt.daily_extrema([1.0, 2.0, 3.0], [0, 3600, 3600])


def test_cli_writes_default_output_name(tmp_path, monkeypatch, capsys):
    src = make_forcing(tmp_path / 'f.nc')
    monkeypatch.setattr(sys, 'argv', ['add', '--forcing', str(src)])
    adt.main()
    assert (tmp_path / 'f_tminmax.nc').is_file()
    assert 'TMIN_2maboveground' in capsys.readouterr().out
