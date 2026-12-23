#!/usr/bin/env python3
"""Prepare everything UEB needs to run in ngen with one command.

Run from the ngen run directory. It runs, in order, and stops at the first failure:

  1. build_ueb_config_grids.py   per-catchment UEB files and grids from the GeoPackage
  2. add_daily_temperature.py    copy of the forcing file with daily Tmin/Tmax added
  3. generate_realization.py     ngen realization for the catchments built in step 1, and the
                                 run file ngen-run.json for ngen_bmi

The time range is given once and used by every step. Options this wrapper does not know
(e.g. --resampling, --fill-gaps, --irad, --id-style) are passed on to step 1; run
build_ueb_config_grids.py --help for them. Each script can still be run on its own.

Example:
  python ueb_ngen_prep.py --gpkg config/catchments.gpkg --forcing forcings/forcings.nc \\
      --grid LAI=spatial/lai.tif --grid cc=spatial/cc.tif --grid hcan=spatial/hcan.tif \\
      --start 2010-12-01 --end 2011-01-31T23 --ueb-lib /path/to/libbmiuebcxx.so
"""
import argparse
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def parse_args(argv=None):
    """Parse the wrapper options; unknown options are returned for step 1."""
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0],
                                 epilog='Other options are passed to build_ueb_config_grids.py.')
    ap.add_argument('--gpkg', type=Path, required=True, help='hydrofabric GeoPackage')
    ap.add_argument('--layer', help="GeoPackage layer (default 'divides')")
    ap.add_argument('--forcing', type=Path, required=True, help='ngen forcing NetCDF')
    ap.add_argument('--ueb-lib', required=True,
                    help='libbmiuebcxx.so as ngen will see it (see scripts/build_for_ngen.sh)')
    ap.add_argument('--start', required=True, help='model start, YYYY-MM-DD[THH]')
    ap.add_argument('--end', required=True, help='model end, YYYY-MM-DD[THH]')
    ap.add_argument('--dt', default='1', help='time step in hours (default 1)')
    ap.add_argument('--grid', action='append', default=[], metavar='NAME=PATH',
                    help='static grid (LAI, cc, hcan, slope, aspect); repeat')
    ap.add_argument('--template-dir', type=Path, default=HERE / 'ueb_templates')
    ap.add_argument('--resolution', default='250', help='cell size in metres (default 250)')
    ap.add_argument('--ids', help='comma separated catchment ids (default: all)')
    ap.add_argument('--day-utc-offset', default='0',
                    help='hours from UTC for the Tmin/Tmax day boundary, e.g. -7 (default 0)')
    ap.add_argument('--tminmax-output', type=Path,
                    help='forcing file with Tmin/Tmax (default <forcing>_tminmax.nc)')
    ap.add_argument('--skip-tminmax', action='store_true',
                    help='the forcing file already has TMIN_2maboveground/TMAX_2maboveground')
    ap.add_argument('--realization-output', default='realization_ueb.json')
    ap.add_argument('--global', dest='use_global', action='store_true',
                    help='write a single global bmi_multi realization entry (see '
                         'generate_realization.py --global)')
    ap.add_argument('--run-file', default='ngen-run.json',
                    help='ngen run file for ngen_bmi (default ngen-run.json)')
    ap.add_argument('--overwrite', action='store_true', help='replace existing outputs')
    return ap.parse_known_args(argv)


def build_commands(args, extra):
    """Return the (name, argv) list for the steps, in run order."""
    py = sys.executable
    step1 = [py, str(HERE / 'build_ueb_config_grids.py'), '--gpkg', str(args.gpkg),
             '--template-dir', str(args.template_dir), '--resolution', args.resolution,
             '--start', args.start, '--end', args.end, '--dt', args.dt]
    if args.layer:
        step1 += ['--layer', args.layer]
    if args.ids:
        step1 += ['--ids', *[i for i in args.ids.split(',') if i]]  # builder wants separate values
    for g in args.grid:
        step1 += ['--grid', g]
    if args.overwrite:
        step1.append('--overwrite')
    step1 += extra
    cmds = [('1/3 build UEB files', step1)]

    forcing = args.forcing
    if not args.skip_tminmax:
        forcing = args.tminmax_output or args.forcing.with_name(
            args.forcing.stem + '_tminmax' + args.forcing.suffix)
        step2 = [py, str(HERE / 'add_daily_temperature.py'), '--forcing', str(args.forcing),
                 '--output', str(forcing), '--utc-offset', args.day_utc_offset]
        if args.overwrite:
            step2.append('--overwrite')
        cmds.append(('2/3 add daily Tmin/Tmax', step2))

    step3 = [py, str(HERE / 'generate_realization.py'), '--ueb-lib', args.ueb_lib,
             '--forcing', str(forcing), '--gpkg', str(args.gpkg),
             '--output', args.realization_output, '--run-file', args.run_file]
    if args.layer:
        step3 += ['--layer', args.layer]
    if args.ids:
        step3 += ['--ids', args.ids]
    if args.use_global:
        step3.append('--global')
    cmds.append(('3/3 write realization', step3))
    return cmds


def main(argv=None):
    """Run the three preparation steps in order."""
    args, extra = parse_args(argv)
    for name, cmd in build_commands(args, extra):
        print(f'\n=== {name} ===', flush=True)
        rc = subprocess.call(cmd)
        if rc != 0:
            sys.exit(f'\nStep {name} failed (exit code {rc}); later steps were not run.')
    print('\nAll steps finished. Use the ngen command printed above.')


if __name__ == '__main__':
    main()
