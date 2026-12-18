#!/usr/bin/env python3
"""Add daily minimum/maximum air temperature to an ngen NetCDF forcing file.

UEB's BMI has two inputs, Tmin and Tmax, that ngen must be able to supply. Hourly forcings such as
AORC have air temperature only, so this tool derives them: for every catchment and every
calendar day it takes the minimum and maximum of the hourly temperature and writes them back at
each hourly step of that day, as two new variables, TMIN_2maboveground and TMAX_2maboveground.
They keep the unit of the source variable (K for AORC); ngen converts to degC for UEB.

The input file is never modified: a new file is written (a copy plus the two variables).

Example:
 python add_daily_temperature.py --forcing forcings/forcings.nc --output forcings/forcings_tminmax.nc
then point the forcing at the new file and map the UEB inputs in the realization:
 "Tmin": "TMIN_2maboveground", "Tmax": "TMAX_2maboveground"

Days are UTC calendar days by default (UEB runs with a UTC offset of 0). Use --utc-offset to
define days in local time, e.g. -7 for Utah. Days that are only partly covered by the file (the
first and last) use the hours available and are reported.
"""

import argparse
from pathlib import Path
import shutil
import sys

import netCDF4
import numpy as np

SECONDS_PER_DAY = 86400
TMIN_NAME = 'TMIN_2maboveground'
TMAX_NAME = 'TMAX_2maboveground'


def daily_extrema(values, seconds, utc_offset_hours=0.0):
    """Daily (min, max) of 1-D `values`, repeated at every step of the day.

    `seconds` are the epoch times of the samples (must increase). A day runs from local midnight,
    where local time is UTC + utc_offset_hours. NaNs are ignored. Returns (tmin, tmax, n_partial)
    where n_partial counts days that do not have a full 24 h of samples.
    """
    values = np.asarray(values, dtype=np.float64)
    seconds = np.asarray(seconds, dtype=np.int64)
    if values.shape != seconds.shape or values.ndim != 1 or values.size == 0:
        raise ValueError('values and seconds must be 1-D arrays of the same non-zero length')
    if np.any(np.diff(seconds) <= 0):
        raise ValueError('time values must be strictly increasing')
    days = np.floor_divide(seconds + int(round(utc_offset_hours * 3600)), SECONDS_PER_DAY)
    starts = np.concatenate(([0], np.flatnonzero(np.diff(days)) + 1))
    counts = np.diff(np.concatenate((starts, [values.size])))
    with np.errstate(all='ignore'):
        tmin = np.fmin.reduceat(values, starts)
        tmax = np.fmax.reduceat(values, starts)
    if np.isnan(tmin).any():
        raise ValueError('a day has no valid temperature values')
    step = np.median(np.diff(seconds)) if seconds.size > 1 else SECONDS_PER_DAY
    full = int(round(SECONDS_PER_DAY / step))
    n_partial = int(np.sum(counts != full))
    return np.repeat(tmin, counts), np.repeat(tmax, counts), n_partial


def find_time_axis(var):
    """Index of the time dimension of a (feature, time) or (time, feature) variable."""
    names = [d.lower() for d in var.dimensions]
    if var.ndim != 2:
        raise ValueError(f'{var.name} must be 2-D (catchment, time); got dimensions {var.dimensions}')
    return names.index('time') if 'time' in names else 1


def time_seconds(ds, var, time_axis):
    """Epoch seconds as an array shaped like `var`."""
    if 'Time' not in ds.variables:
        raise ValueError('forcing file has no Time variable')
    t = np.ma.filled(ds.variables['Time'][:], 0).astype(np.int64)
    if t.ndim == 2:
        if t.shape != var.shape:
            raise ValueError(f'Time shape {t.shape} differs from {var.name} shape {var.shape}')
        return t
    if t.ndim == 1 and t.shape[0] == var.shape[time_axis]:
        return np.broadcast_to(t if time_axis == 1 else t[:, None], var.shape).copy()
    raise ValueError(f'Cannot match Time {t.shape} to {var.name} {var.shape}')


def add_daily_temperature(forcing, output, temperature_var='TMP_2maboveground',
                          utc_offset_hours=0.0, overwrite=False):
    """Copy `forcing` to `output` and add daily Tmin/Tmax variables; return the partial-day count."""
    forcing, output = Path(forcing), Path(output)
    if not forcing.is_file():
        raise FileNotFoundError(f'Forcing file not found: {forcing}')
    if forcing.resolve() == output.resolve():
        raise ValueError('--output must differ from --forcing (the input is never modified)')
    if output.exists() and not overwrite:
        raise FileExistsError(f'{output} exists; use --overwrite')
    with netCDF4.Dataset(forcing) as src:
        if temperature_var not in src.variables:
            raise ValueError(f'{temperature_var!r} not in {forcing}; variables: {sorted(src.variables)}')
        for name in (TMIN_NAME, TMAX_NAME):
            if name in src.variables:
                raise ValueError(f'{forcing} already has {name}')
        var = src.variables[temperature_var]
        axis = find_time_axis(var)
        data = np.ma.filled(var[:].astype(np.float64), np.nan)
        seconds = time_seconds(src, var, axis)
        units = getattr(var, 'units', '')
        fill = getattr(var, '_FillValue', None)
        dims = var.dimensions
        dtype = var.dtype
    if axis == 0:
        data, seconds = data.T, seconds.T
    tmin = np.empty_like(data)
    tmax = np.empty_like(data)
    partial = 0
    for i in range(data.shape[0]):
        tmin[i], tmax[i], p = daily_extrema(data[i], seconds[i], utc_offset_hours)
        partial = max(partial, p)
    if axis == 0:
        tmin, tmax = tmin.T, tmax.T
    shutil.copyfile(forcing, output)
    with netCDF4.Dataset(output, 'a') as dst:
        for name, arr, what in ((TMIN_NAME, tmin, 'minimum'), (TMAX_NAME, tmax, 'maximum')):
            kwargs = {'fill_value': fill} if fill is not None else {}
            v = dst.createVariable(name, dtype, dims, **kwargs)
            v.units = units
            v.long_name = f'Daily {what} of {temperature_var} (derived by add_daily_temperature.py)'
            v[:] = arr.astype(dtype)
    return partial


def main():
    """Command-line entry point."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--forcing', type=Path, required=True, help='Input ngen NetCDF forcing file')
    ap.add_argument('--output', type=Path, help='Output file (default: <forcing>_tminmax.nc beside the input)')
    ap.add_argument('--temperature-var', default='TMP_2maboveground', help='Hourly air temperature variable')
    ap.add_argument('--utc-offset', type=float, default=0.0,
                    help='Hours from UTC that define the start of a day, e.g. -7 for Utah (default 0)')
    ap.add_argument('--overwrite', action='store_true', help='Replace an existing output file')
    args = ap.parse_args()
    out = args.output or args.forcing.with_name(args.forcing.stem + '_tminmax' + args.forcing.suffix)
    try:
        partial = add_daily_temperature(args.forcing, out, args.temperature_var, args.utc_offset, args.overwrite)
    except (OSError, ValueError) as exc:
        ap.error(str(exc))
    if partial:
        print(f'NOTICE: {partial} day(s) have fewer than 24 h of data (normally the first and last day); '
              'Tmin/Tmax for those use the hours available.', file=sys.stderr)
    print(f'Wrote {out}\nIn the realization use the new file as the forcing path and map: '
          f'"Tmin": "{TMIN_NAME}", "Tmax": "{TMAX_NAME}"')


if __name__ == '__main__':
    main()
