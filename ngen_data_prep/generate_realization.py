#!/usr/bin/env python3
"""Write an ngen realization file that runs UEB on the catchments built by build_ueb_config_grids.py.

By default the realization has one explicit ``bmi_c++`` UEB entry per catchment. With ``--global``
it has instead a single global ``bmi_multi`` entry whose one UEB module has
``config/cat_config/ueb/{{id}}/control.dat`` as ``init_config``. ngen does not expand ``{{id}}``
for a global single-module formulation; it does so only inside a ``bmi_multi``. A global
realization is shorter and is what ``ngen_bmi.Project`` finds UEB in; both give the same results.

Start and end times are read from each catchment's ``control.dat`` (UEB takes its timing from
there), so the realization cannot disagree with the UEB files. The script also checks what ngen
needs at run time and prints the matching ``ngen`` command. Nothing in ngen is modified.

With ``--run-file`` it also writes an ngen run file (``ngen-run.json``, read by
``ngen_bmi.Project.from_run`` and ``ngen-bmi plugin run``): the realization, the GeoPackage and
the catchments (``"all"`` when they are every catchment of the GeoPackage, otherwise the
list) with the nexuses they drain to. Paths are
written as given; ``ngen_bmi`` takes relative ones from the run file's folder.

Example (from the ngen run directory):

    python generate_realization.py --ueb-lib /path/to/libbmiuebcxx.so \
        --forcing forcings/forcings_tminmax.nc --gpkg config/catchments.gpkg \
        --output realization_ueb.json
"""
import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys

# BMI input name -> CSDMS standard name that ngen must supply. Tmin/Tmax have no standard name in
# AORC, so they point at the variables written by add_daily_temperature.py.
VARIABLES_NAMES_MAP = {
    'Prec': 'atmosphere_water__liquid_equivalent_precipitation_rate',
    'Ta': 'land_surface_air__temperature',
    'Tmin': 'TMIN_2maboveground',
    'Tmax': 'TMAX_2maboveground',
    'qair': 'atmosphere_air_water~vapor__relative_saturation',
    'uebu2d': 'land_surface_wind__x_component_of_velocity',
    'uebv2d': 'land_surface_wind__y_component_of_velocity',
    'Qli': 'land_surface_radiation~incoming~longwave__energy_flux',
    'Qsi': 'land_surface_radiation~incoming~shortwave__energy_flux',
    'AP': 'land_surface_air__pressure',
}


def discover_ids(ueb_dir):
    """Return the sorted catchment ids that have a control.dat under ueb_dir."""
    return sorted(p.parent.name for p in Path(ueb_dir).glob('*/control.dat'))


def read_control_times(control_path):
    """Return (start, end) datetimes from a control.dat (lines 9 and 10: year month day hour)."""
    lines = [ln.strip() for ln in Path(control_path).read_text().splitlines() if ln.strip()]
    out = []
    for line in lines[8:10]:
        y, m, d, h = line.split()[:4]
        out.append(datetime(int(y), int(m), int(d)) + timedelta(hours=float(h)))
    if len(out) != 2:
        raise ValueError(f'{control_path}: cannot read start/end times')
    return out[0], out[1]


def read_control_dt(control_path):
    """Return the time step in hours from a control.dat (line 11)."""
    lines = [ln.strip() for ln in Path(control_path).read_text().splitlines() if ln.strip()]
    return float(lines[10].split()[0])


def _rel(path):
    """Return a relative path with a leading ./ (ngen resolves it from its working directory)."""
    p = Path(path)
    return str(p) if p.is_absolute() else f'./{p}'


def module_block(cat_id, ueb_lib, ueb_dir, forcing, output_variables):
    """Return the ngen formulation + forcing entry for one catchment."""
    return {
        'formulations': [{
            'name': 'bmi_c++',
            'params': {
                'model_type_name': 'UEB',
                'library_file': str(ueb_lib),
                'init_config': f'{ueb_dir}/{cat_id}/control.dat',
                'main_output_variable': 'SWIT',
                'output_variables': list(output_variables),
                'uses_forcing_file': False,
                'allow_exceed_end_time': True,
                'variables_names_map': dict(VARIABLES_NAMES_MAP),
            },
        }],
        'forcing': {'path': _rel(forcing), 'provider': 'NetCDF', 'enable_cache': False},
    }


def global_block(ueb_lib, ueb_dir, forcing, output_variables):
    """Return one global entry that runs UEB on every catchment.

    The UEB module sits inside a ``bmi_multi`` because ngen expands ``{{id}}`` in ``init_config``
    only for nested modules. The outer formulation needs ``model_type_name`` and
    ``main_output_variable`` (ngen reads both with ``.at()``), and it repeats ``output_variables``
    so the CSV columns match the per-catchment realization.
    """
    block = module_block('{{id}}', ueb_lib, ueb_dir, forcing, output_variables)
    inner = block['formulations'][0]
    block['formulations'] = [{
        'name': 'bmi_multi',
        'params': {
            'model_type_name': 'bmi_multi',
            'main_output_variable': inner['params']['main_output_variable'],
            'init_config': '',
            'uses_forcing_file': False,
            'allow_exceed_end_time': True,
            'output_variables': list(output_variables),
            'modules': [inner],
        },
    }]
    return block


def build_realization(ids, times, ueb_lib, ueb_dir, forcing, output_root, dt_seconds,
                      output_variables, use_global=False):
    """Return the realization dict for the given catchment ids.

    With ``use_global`` the realization has a single ``global`` entry instead of one entry per
    catchment, and ngen runs it on whatever catchments it is given on the command line.
    """
    start, end = times
    real = {
        'time': {
            'start_time': start.strftime('%Y-%m-%d %H:%M:%S'),
            'end_time': end.strftime('%Y-%m-%d %H:%M:%S'),
            'output_interval': dt_seconds,
        },
        'output_root': str(output_root),
    }
    if use_global:
        real['global'] = global_block(ueb_lib, ueb_dir, forcing, output_variables)
    else:
        real['catchments'] = {i: module_block(i, ueb_lib, ueb_dir, forcing, output_variables)
                              for i in ids}
    return real


def check_forcing(forcing, ids, times):
    """Return a list of problems with the forcing file (missing variables, ids, dates)."""
    import numpy as np
    import xarray as xr
    problems = []
    needed = [v for k, v in VARIABLES_NAMES_MAP.items() if k in ('Tmin', 'Tmax')]
    with xr.open_dataset(forcing, decode_times=False) as ds:
        for v in needed:
            if v not in ds.variables:
                problems.append(f'forcing lacks {v} (run add_daily_temperature.py)')
        if 'ids' in ds.variables:
            have = {str(x) for x in ds['ids'].values}
            missing = [i for i in ids if i not in have]
            if missing:
                problems.append(f'{len(missing)} catchment(s) not in the forcing file, e.g. '
                                f'{missing[:3]}')
        if 'Time' in ds.variables:
            t = np.asarray(ds['Time'].values)
            lo = datetime.utcfromtimestamp(float(t.min()))
            hi = datetime.utcfromtimestamp(float(t.max()))
            if times[0] < lo or times[1] > hi:
                problems.append(f'run {times[0]}..{times[1]} is outside the forcing '
                                f'coverage {lo}..{hi}')
    return problems


def read_divides(gpkg, layer='divides'):
    """Return the divides table and the name of its catchment id column."""
    import geopandas as gpd
    gdf = gpd.read_file(gpkg, layer=layer)
    return gdf, 'divide_id' if 'divide_id' in gdf.columns else 'id'


def nexus_ids(gdf, col, ids):
    """Return the nexus ids (toid) the given catchments drain to, sorted."""
    sub = gdf[gdf[col].isin(ids)]
    return sorted({str(t) for t in sub['toid'].dropna()})


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--ueb-lib', required=True,
                    help='libbmiuebcxx.so as ngen will see it (see scripts/build_for_ngen.sh)')
    ap.add_argument('--forcing', required=True,
                    help='forcing NetCDF with Tmin/Tmax (see add_daily_temperature.py)')
    ap.add_argument('--ueb-dir', default='config/cat_config/ueb',
                    help='folder holding <id>/control.dat, relative to the ngen run dir')
    ap.add_argument('--output', default='realization_ueb.json')
    ap.add_argument('--output-root', default='./outputs/ngen')
    ap.add_argument('--ids', help='comma separated catchment ids (default: every folder found)')
    ap.add_argument('--gpkg', help='hydrofabric GeoPackage, to print the matching nexus ids')
    ap.add_argument('--layer', default='divides')
    ap.add_argument('--output-variables', default='SWIT,SWE_kg_m2',
                    help='comma separated UEB outputs written to the ngen CSV')
    ap.add_argument('--no-check-forcing', action='store_true',
                    help='skip opening the forcing file')
    ap.add_argument('--global', dest='use_global', action='store_true',
                    help='write one global bmi_multi entry with {{id}} in init_config instead of '
                         'one entry per catchment (the checks still cover every catchment)')
    ap.add_argument('--run-file',
                    help='also write an ngen run file (ngen-run.json) here; needs --gpkg')
    return ap.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.run_file and not args.gpkg:
        sys.exit('--run-file needs --gpkg (the run file names the hydrofabric).')
    ueb_dir = Path(args.ueb_dir)
    found = discover_ids(ueb_dir)
    ids = [s.strip() for s in args.ids.split(',')] if args.ids else found
    if not ids:
        sys.exit(f'No <id>/control.dat found under {ueb_dir}; run build_ueb_config_grids.py first.')
    unknown = [i for i in ids if i not in found]
    if unknown:
        sys.exit(f'No control.dat for {unknown[:5]} under {ueb_dir}.')

    ranges = {i: read_control_times(ueb_dir / i / 'control.dat') for i in ids}
    dts = {read_control_dt(ueb_dir / i / 'control.dat') for i in ids}
    if len(set(ranges.values())) > 1 or len(dts) > 1:
        sys.exit('Catchments have different start/end/dt in control.dat; rebuild them with one '
                 '--start/--end/--dt.')
    times = ranges[ids[0]]
    dt_seconds = int(round(dts.pop() * 3600))

    warnings = []
    if not Path(args.ueb_lib).exists():
        warnings.append(f'--ueb-lib {args.ueb_lib} does not exist on this machine '
                        '(fine if it is a path inside a container)')
    missing_out = [i for i in ids if not (Path(args.output_root) / i).is_dir()]
    if missing_out:
        warnings.append(f'{len(missing_out)} folder(s) missing under {args.output_root}, '
                        f'e.g. {args.output_root}/{missing_out[0]} (UEB writes there)')
    if not args.no_check_forcing:
        if Path(args.forcing).exists():
            warnings += check_forcing(args.forcing, ids, times)
        else:
            warnings.append(f'forcing {args.forcing} not found here; not checked')

    real = build_realization(ids, times, args.ueb_lib, f'./{Path(args.ueb_dir)}', args.forcing,
                             args.output_root, dt_seconds,
                             [v.strip() for v in args.output_variables.split(',')],
                             use_global=args.use_global)
    Path(args.output).write_text(json.dumps(real, indent=2) + '\n')
    kind = 'global entry for' if args.use_global else 'entries for'
    print(f'Wrote {args.output}: {kind} {len(ids)} catchments, {times[0]} .. {times[1]}, '
          f'step {dt_seconds} s')
    for w in warnings:
        print('WARNING:', w)

    nex_list = []
    if args.gpkg:
        divides, col = read_divides(args.gpkg, args.layer)
        nex_list = nexus_ids(divides, col, ids)
    nex = ','.join(nex_list)
    if args.run_file:
        # "all" only when the realization covers every catchment of the GeoPackage: otherwise
        # ngen would also run catchments that have no UEB files.
        all_ids = {str(i) for i in divides[col].dropna()}
        subset = args.ids is not None or set(ids) != all_ids
        spec = {'schema_version': 1, 'realization': str(args.output),
                'catchment_data': str(args.gpkg), 'nexus_data': str(args.gpkg),
                'catchments': ids if subset else 'all', 'nexus': nex_list if subset else 'all'}
        Path(args.run_file).write_text(json.dumps(spec, indent=2) + '\n')
        print(f'Wrote {args.run_file} for ngen_bmi (Project.from_run / ngen-bmi plugin run)')
    gpkg = args.gpkg or '<catchments.gpkg>'
    print('\nRun from the ngen run directory (pass the nexuses these catchments drain to;'
          ' otherwise ngen stops with "Can not release water from an empty nexus"):')
    print(f'  ngen {gpkg} "{",".join(ids)}" {gpkg} "{nex or "<nexus ids>"}" {args.output}')


if __name__ == '__main__':
    main()
