"""Tests for build_ueb_config_grids.py. Pure Python: no UEB build and no network needed.

Run from ngen_data_prep/:  python -m pytest tests
"""
import importlib.util
import re
import shutil
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
import rasterio
import xarray as xr
from rasterio.transform import from_origin
from shapely.geometry import box

HERE = Path(__file__).resolve().parent
PREP = HERE.parent
TEMPLATES = PREP / 'ueb_templates'

spec = importlib.util.spec_from_file_location('builder', PREP / 'build_ueb_config_grids.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

X0, Y0 = -1_500_000, 2_000_000  # EPSG:5070, aligned to the 250 m grid used below


def write_tif(path, value=1.0, hole=None, array=None, scale=None, dtype='float32'):
    n = 80  # 4000 m square, covers both catchments
    arr = np.full((n, n), value, np.float32) if array is None else np.asarray(array, np.float32)
    if hole:
        arr[hole] = -9999
    with rasterio.open(path, 'w', driver='GTiff', height=n, width=n, count=1, dtype=dtype,
                       crs=5070, transform=from_origin(X0 - 250, Y0 + 1000, 50, 50), nodata=-9999) as dst:
        dst.write(arr.astype(dtype), 1)
        if scale is not None:
            dst.scales = (scale,)


@pytest.fixture
def case(tmp_path):
    """Two adjacent 1000 m x 750 m catchments (cat-10, cat-11) and full-coverage rasters."""
    geo = gpd.GeoDataFrame(
        {'id': ['wb-10', 'wb-11'], 'divide_id': ['cat-10', 'cat-11']},
        geometry=[box(X0, Y0, X0 + 1000, Y0 + 750), box(X0 + 1000, Y0, X0 + 2000, Y0 + 750)],
        crs=5070).to_crs(4326)
    geojson = tmp_path / 'c.geojson'
    geo.to_file(geojson, driver='GeoJSON')
    write_tif(tmp_path / 'lai.tif', 2.0)
    write_tif(tmp_path / 'cc.tif', 0.5)
    root = tmp_path / 'run'
    root.mkdir()
    return {'tmp': tmp_path, 'geojson': geojson, 'root': root,
            'out': root / 'config' / 'cat_config' / 'ueb', 'lai': tmp_path / 'lai.tif'}


def run(case, *extra, templates=TEMPLATES, lai=None, source=None):
    argv = ['build', *(source or ('--geojson', str(case['geojson']))), '--template-dir', str(templates),
            '--output', str(case['out']), '--project-root', str(case['root']),
            '--resolution', '250', *(() if lai is False else ('--lai', str(lai or case['lai']))), *map(str, extra)]
    old = sys.argv
    sys.argv = argv
    try:
        builder.main()
    finally:
        sys.argv = old


def lines(path):
    return path.read_text().splitlines()


# ---- naming -----------------------------------------------------------------------------------

@pytest.mark.parametrize('row,style,expected', [
    ({'id': 'wb-5', 'divide_id': 'cat-5'}, 'cat', 'cat-5'),
    ({'id': 'wb-5', 'divide_id': 'cat-5'}, 'wb', 'wb-5'),
    ({'id': 'wb-5'}, 'cat', 'cat-5'),
    ({'divide_id': 'cat-7'}, 'wb', 'wb-7'),
    ({'id': 'zone-A'}, 'cat', 'zone-A'),
])
def test_output_name(row, style, expected):
    assert builder.output_name(row, style) == expected


def test_output_name_rejects_unknown_id():
    with pytest.raises(ValueError):
        builder.output_name({'id': 'nonsense'})


def test_id_aliases_cover_both_styles():
    assert {'cat-3', 'wb-3'} <= builder.id_aliases({'id': 'wb-3', 'divide_id': 'cat-3'})


# ---- generated files --------------------------------------------------------------------------

def test_file_set_and_cat_folder_names(case):
    run(case)
    assert sorted(p.name for p in case['out'].iterdir()) == ['cat-10', 'cat-11']
    names = {p.name for p in (case['out'] / 'cat-10').iterdir()}
    assert {'control.dat', 'param.dat', 'siteinitial.dat', 'inputcontrol.dat', 'outputcontrol.dat',
            'watershed.nc', 'latitude.nc', 'longitude.nc', 'LAI.nc'} <= names
    assert (case['root'] / 'outputs' / 'ngen' / 'cat-10').is_dir()


def test_id_style_wb(case):
    run(case, '--id-style', 'wb')
    assert sorted(p.name for p in case['out'].iterdir()) == ['wb-10', 'wb-11']


def test_control_paths_dates_dt_and_utc_offset(case):
    run(case, '--start', '2015-12-01', '--end', '2015-12-30T23', '--dt', '1')
    c = lines(case['out'] / 'cat-10' / 'control.dat')
    assert c[1:7] == [
        './config/cat_config/ueb/cat-10/param.dat',
        './config/cat_config/ueb/cat-10/siteinitial.dat',
        './config/cat_config/ueb/cat-10/inputcontrol.dat',
        './config/cat_config/ueb/cat-10/outputcontrol.dat',
        './outputs/ngen/cat-10/aggout.nc',
        './config/cat_config/ueb/cat-10/watershed.nc']
    assert c[7] == 'watershed y x'
    assert c[8].split() == ['2015', '12', '01', '0.0']
    assert c[9].split() == ['2015', '12', '30', '23.0']
    assert float(c[10]) == 1.0
    assert float(c[11]) == 0.0  # UTC, because ngen forcing is UTC


def test_utc_offset_override(case):
    run(case, '--utc-offset', '-7')
    assert float(lines(case['out'] / 'cat-10' / 'control.dat')[11]) == -7.0


def test_start_requires_end(case):
    with pytest.raises(SystemExit):
        run(case, '--start', '2015-12-01')


def test_irad_default_is_2_and_override(case):
    run(case)
    p = lines(case['out'] / 'cat-10' / 'param.dat')
    assert p[next(i for i, l in enumerate(p) if l.startswith('irad')) + 1].strip() == '2'
    run(case, '--irad', '1', '--overwrite')
    p = lines(case['out'] / 'cat-10' / 'param.dat')
    assert p[next(i for i, l in enumerate(p) if l.startswith('irad')) + 1].strip() == '1'


def test_siteinitial_points_at_generated_grids(case):
    run(case, '--grid', f"cc={case['tmp'] / 'cc.tif'}")
    s = (case['out'] / 'cat-10' / 'siteinitial.dat').read_text()
    assert './config/cat_config/ueb/cat-10/LAI.nc LAI' in s
    assert './config/cat_config/ueb/cat-10/cc.nc cc' in s


def test_grids_share_shape_and_mask(case):
    run(case)
    d = case['out'] / 'cat-10'
    mask = xr.open_dataset(d / 'watershed.nc', mask_and_scale=False)['watershed'].values == 1
    lai = xr.open_dataset(d / 'LAI.nc', mask_and_scale=False)['LAI'].values
    assert lai.shape == mask.shape and mask.sum() == 12
    assert np.all(lai[mask] == 2.0) and np.all(lai[~mask] == -9999)
    assert xr.open_dataset(d / 'LAI.nc')['LAI'].dims == ('y', 'x')


def test_existing_output_protected_until_overwrite(case):
    run(case)
    with pytest.raises(FileExistsError):
        run(case)
    run(case, '--overwrite')


# ---- selection and safeguards -----------------------------------------------------------------

def test_ids_accepts_cat_or_wb_and_filters(case):
    run(case, '--ids', 'wb-11')
    assert [p.name for p in case['out'].iterdir()] == ['cat-11']


def test_ids_typo_is_an_error(case, capsys):
    with pytest.raises(SystemExit):
        run(case, '--ids', 'cat-10', 'cat-99')  # one valid id must not mask the typo
    err = capsys.readouterr().err
    assert 'not found' in err and 'cat-99' in err
    assert not case['out'].exists()


def test_max_cells_cap(case):
    with pytest.raises(ValueError, match='max-cells'):
        run(case, '--max-cells', '5')


def test_nodata_inside_catchment_is_an_error_and_fill_gaps_fixes_it(case):
    write_tif(case['tmp'] / 'cc_hole.tif', 0.5, hole=(slice(18, 24), slice(18, 24)))
    args = ['--resolution', '50', '--grid', f"cc={case['tmp'] / 'cc_hole.tif'}", '--resampling', 'nearest']
    # run() already passes --resolution 250; argparse takes the last value
    with pytest.raises(ValueError, match='nodata'):
        run(case, *args)
    run(case, *args, '--fill-gaps', '--overwrite')
    cc = xr.open_dataset(case['out'] / 'cat-10' / 'cc.nc', mask_and_scale=False)['cc'].values
    mask = xr.open_dataset(case['out'] / 'cat-10' / 'watershed.nc', mask_and_scale=False)['watershed'].values == 1
    assert np.allclose(cc[mask], 0.5, atol=1e-5)  # constant field: a correct fill reproduces it exactly


def test_cc_outside_0_1_rejected(case):
    write_tif(case['tmp'] / 'cc_bad.tif', 35.0)
    with pytest.raises(ValueError, match='cc'):
        run(case, '--grid', f"cc={case['tmp'] / 'cc_bad.tif'}")


def test_path_with_whitespace_rejected(case):
    # Paths are written relative to the project root, so the space must be inside it.
    case['out'] = case['root'] / 'my cfg'
    with pytest.raises(ValueError, match='[Ww]hitespace'):
        run(case)


# ---- outputcontrol ----------------------------------------------------------------------------

def test_outputcontrol_default_is_minimal_and_all_keeps_template(case):
    run(case)
    oc = lines(case['out'] / 'cat-10' / 'outputcontrol.dat')
    assert oc[3] == '3'
    assert [l.split()[0] for l in oc[4:7]] == ['SWE', 'SWIT', 'SWISM']
    assert all('./outputs/ngen/cat-10/' in l for l in [oc[2], *oc[4:7]])
    run(case, '--output-vars', 'all', '--overwrite')
    full = lines(case['out'] / 'cat-10' / 'outputcontrol.dat')
    assert int(full[3]) == 66


def test_outputcontrol_unknown_var_is_an_error(case):
    with pytest.raises(ValueError, match='NOPE'):
        run(case, '--output-vars', 'SWE', 'NOPE')


def test_outputcontrol_with_trailing_comments(case, tmp_path):
    tpl = tmp_path / 'tpl'
    shutil.copytree(TEMPLATES, tpl)
    (tpl / 'outputcontrol.dat').write_text(
        'OUTPUT VARIABLES\n'
        '1                 // number of point details\n'
        '1 1 Point00.txt    // y, x, file\n'
        '3                //number of netcdf outputs\n'
        'SWE SWE.nc m      //symbol, file name, unit\n'
        'SWIT SWIT.nc m\n'
        'SWISM SWISM.nc m\n'
        '0                   //aggregated outputs\n'
        'SWE m AVE\n')
    run(case, templates=tpl)
    oc = lines(case['out'] / 'cat-10' / 'outputcontrol.dat')
    assert oc[1] == '1' and oc[2] == '1 1 ./outputs/ngen/cat-10/Point00.txt'
    assert oc[3] == '3' and oc[4] == 'SWE ./outputs/ngen/cat-10/SWE.nc m'
    assert not any('//' in l for l in oc)


# ---- control.dat rewriting unit tests ---------------------------------------------------------

def test_rewrite_control_rejects_unexpected_layout(tmp_path):
    bad = (TEMPLATES / 'control.dat').read_text().splitlines()
    bad[7] = 'watershed'
    with pytest.raises(ValueError, match='layout'):
        builder.rewrite_control('\n'.join(bad), tmp_path / 'd', tmp_path / 'o', tmp_path)


@pytest.mark.parametrize('text,expected', [
    ('2015-12-01', '2015 12 01 0.0'),
    ('2015-12-30T23', '2015 12 30 23.0'),
    ('2015-12-30 06:30', '2015 12 30 6.5'),
])
def test_parse_datetime_arg(text, expected):
    assert builder.parse_datetime_arg(text) == expected


def test_parse_datetime_arg_rejects_garbage():
    with pytest.raises(Exception):
        builder.parse_datetime_arg('12/01/2015')
    with pytest.raises(Exception):
        builder.parse_datetime_arg('2015-12-01T24')


# ---- review follow-ups: silent-wrong-value bugs --------------------------------------------------

BIG_HOLE = (slice(10, 20), slice(10, 20))  # well inside cat-10 (rows 5..19, cols 5..24 of the 50 m raster)


def test_fill_gaps_never_leaves_zero_or_nodata_when_too_far(case, monkeypatch):
    write_tif(case['tmp'] / 'cc_big.tif', 0.5, hole=BIG_HOLE)
    args = ['--resolution', '50', '--grid', f"cc={case['tmp'] / 'cc_big.tif'}", '--resampling', 'nearest', '--fill-gaps']
    monkeypatch.setattr(builder, 'FILL_MAX_DISTANCE_PX', 1)
    with pytest.raises(ValueError, match='could not be filled'):
        run(case, *args)
    monkeypatch.setattr(builder, 'FILL_MAX_DISTANCE_PX', 100)
    run(case, *args, '--overwrite')
    cc = xr.open_dataset(case['out'] / 'cat-10' / 'cc.nc', mask_and_scale=False)['cc'].values
    mask = xr.open_dataset(case['out'] / 'cat-10' / 'watershed.nc', mask_and_scale=False)['watershed'].values == 1
    assert np.allclose(cc[mask], 0.5, atol=1e-5)


def test_geotiff_scale_factor_is_applied(case):
    write_tif(case['tmp'] / 'lai_scaled.tif', 20, scale=0.1, dtype='int16')
    run(case, lai=case['tmp'] / 'lai_scaled.tif')
    d = case['out'] / 'cat-10'
    lai = xr.open_dataset(d / 'LAI.nc', mask_and_scale=False)['LAI'].values
    mask = xr.open_dataset(d / 'watershed.nc', mask_and_scale=False)['watershed'].values == 1
    assert np.allclose(lai[mask], 2.0, atol=1e-4)


@pytest.mark.parametrize('name,value', [('LAI', 35.0), ('hcan', 500.0), ('slope', 120.0), ('aspect', 400.0)])
def test_implausible_values_rejected(case, name, value):
    write_tif(case['tmp'] / 'bad.tif', value)
    args = ['--grid', f"{name}={case['tmp'] / 'bad.tif'}"]
    with pytest.raises(ValueError, match='outside'):
        run(case, *args) if name != 'LAI' else run(case, lai=case['tmp'] / 'bad.tif')


def test_aspect_is_never_interpolated(case):
    cols = np.arange(80)
    arr = np.tile(np.where(cols % 2 == 0, 359.0, 1.0), (80, 1))  # bilinear would produce ~180
    write_tif(case['tmp'] / 'aspect.tif', array=arr)
    run(case, '--grid', f"aspect={case['tmp'] / 'aspect.tif'}")
    d = case['out'] / 'cat-10'
    asp = xr.open_dataset(d / 'aspect.nc', mask_and_scale=False)['aspect'].values
    mask = xr.open_dataset(d / 'watershed.nc', mask_and_scale=False)['watershed'].values == 1
    assert set(np.unique(asp[mask])) <= {1.0, 359.0}


def test_flat_aspect_minus_one_becomes_zero(case):
    write_tif(case['tmp'] / 'aspect.tif', -1.0)
    run(case, '--grid', f"aspect={case['tmp'] / 'aspect.tif'}")
    d = case['out'] / 'cat-10'
    asp = xr.open_dataset(d / 'aspect.nc', mask_and_scale=False)['aspect'].values
    mask = xr.open_dataset(d / 'watershed.nc', mask_and_scale=False)['watershed'].values == 1
    assert np.all(asp[mask] == 0.0)


def test_missing_dates_warns_and_given_dates_report_memory(case, capsys):
    run(case)
    assert 'template dates' in capsys.readouterr().err
    run(case, '--start', '2015-12-01', '--end', '2015-12-30T23', '--overwrite')
    err = capsys.readouterr().err
    assert 'template dates' not in err and 'estimated UEB output buffers' in err


# ---- review follow-ups: previously untested paths ---------------------------------------------

def make_nc_source(path, case, base=1.0, with_time=False):
    b = gpd.read_file(case['geojson']).total_bounds  # lon/lat bounds of both catchments
    lons = np.arange(b[0] - 0.02, b[2] + 0.02, 0.002)
    lats = np.arange(b[3] + 0.02, b[1] - 0.02, -0.002)  # descending, as most products are
    f = base + 10.0 * (lons[None, :] - lons.min()) + 0 * lats[:, None]
    data = np.stack([f, f + 5.0]) if with_time else f
    dims = ('time', 'lat', 'lon') if with_time else ('lat', 'lon')
    coords = {'lat': lats, 'lon': lons}
    if with_time:
        coords['time'] = [0, 1]
    xr.Dataset({'LAI': (dims, data.astype(np.float32))}, coords=coords).to_netcdf(path)
    return lons.min()


def active(case, name, var, cat='cat-10'):
    d = case['out'] / cat
    mask = xr.open_dataset(d / 'watershed.nc', mask_and_scale=False)['watershed'].values == 1
    return xr.open_dataset(d / f'{name}.nc', mask_and_scale=False)[var].values, mask


def test_netcdf_source_regridded_correctly(case):
    lon_min = make_nc_source(case['tmp'] / 'lai.nc', case)
    run(case, '--grid', f"LAI={case['tmp'] / 'lai.nc'}::LAI", lai=False)
    lai, mask = active(case, 'LAI', 'LAI')
    lon, _ = active(case, 'longitude', 'longitude')
    # the source is a linear function of longitude, so bilinear regridding must reproduce it
    assert np.allclose(lai[mask], 1.0 + 10.0 * (lon[mask] - lon_min), atol=0.05)


def test_netcdf_time_index_selects_slice(case):
    make_nc_source(case['tmp'] / 'lai_t.nc', case, with_time=True)
    run(case, '--grid', f"LAI={case['tmp'] / 'lai_t.nc'}::LAI", '--time-index', '0', lai=False)
    t0, mask = active(case, 'LAI', 'LAI')
    run(case, '--grid', f"LAI={case['tmp'] / 'lai_t.nc'}::LAI", '--time-index', '1', '--overwrite', lai=False)
    t1, _ = active(case, 'LAI', 'LAI')
    assert np.allclose(t1[mask] - t0[mask], 5.0, atol=1e-3)


def site_record(case, key, cat='cat-10'):
    t = lines(case['out'] / cat / 'siteinitial.dat')
    i = next(i for i, l in enumerate(t) if l.lower().startswith(key + ':'))
    return t[i + 1].strip(), t[i + 2].strip()


def test_coordinate_mode_constant_uses_catchment_centroid(case):
    run(case)
    kind, value = site_record(case, 'latitude')
    lat, mask = active(case, 'latitude', 'latitude')
    assert kind == '0' and abs(float(value) - lat[mask].mean()) < 0.01
    kind, value = site_record(case, 'longitude')
    lon, _ = active(case, 'longitude', 'longitude')
    assert kind == '0' and abs(float(value) - lon[mask].mean()) < 0.01


def test_coordinate_mode_gridded_references_nc_files(case):
    run(case, '--coordinate-mode', 'gridded')
    assert site_record(case, 'latitude') == ('1', './config/cat_config/ueb/cat-10/latitude.nc latitude')
    assert site_record(case, 'longitude') == ('1', './config/cat_config/ueb/cat-10/longitude.nc longitude')


def test_template_gridded_record_without_grid_is_an_error(case, tmp_path):
    tpl = tmp_path / 'tpl'
    shutil.copytree(TEMPLATES, tpl)
    t = (tpl / 'siteinitial.dat').read_text().replace('\r', '').splitlines()
    i = next(i for i, l in enumerate(t) if l.lower().startswith('cc:'))
    t[i + 1] = '1'
    (tpl / 'siteinitial.dat').write_text('\n'.join(t) + '\n')
    with pytest.raises(ValueError, match='needs cc.nc'):
        run(case, templates=tpl)


def test_multiple_rows_with_same_id_are_unioned(case, tmp_path):
    geo = gpd.GeoDataFrame({'id': ['wb-10', 'wb-10'], 'divide_id': ['cat-10', 'cat-10']},
                           geometry=[box(X0, Y0, X0 + 1000, Y0 + 750), box(X0 + 1000, Y0, X0 + 2000, Y0 + 750)],
                           crs=5070).to_crs(4326)
    geo.to_file(case['geojson'], driver='GeoJSON')
    run(case)
    assert [p.name for p in case['out'].iterdir()] == ['cat-10']
    _, mask = active(case, 'LAI', 'LAI')
    assert mask.sum() == 24


# ---- the builder edits records by label, the C++ parsers read them by position ------------------

@pytest.mark.parametrize('name,expected', [('siteinitial', 32), ('inputcontrol', 13), ('param', 33)])
def test_template_record_counts_match_cxx_parsers(name, expected):
    """Counts pinned to the C++ side: SiteVariables (32), ForcingVariables (13), Parameters NPARS (33)."""
    text = (TEMPLATES / f'{name}.dat').read_text().replace('\r', '').splitlines()
    assert sum(bool(re.match(r'^[A-Za-z][A-Za-z0-9_]*\s*:', l)) for l in text) == expected


# ---- GeoPackage input ---------------------------------------------------------------------------

def make_gpkg(case, layers):
    """Write a GeoPackage holding the case catchments as 'divides' plus point layers for 'nexus'/'flowpaths'."""
    gpkg = case['tmp'] / 'h.gpkg'
    divides = gpd.read_file(case['geojson'])
    for name in layers:
        gdf = divides.assign(geometry=divides.geometry.centroid) if name in ('nexus', 'flowpaths') else divides
        gdf.to_file(gpkg, layer=name, driver='GPKG')
    return gpkg


def test_gpkg_defaults_to_divides_layer(case):
    gpkg = make_gpkg(case, ['flowpaths', 'divides', 'nexus'])
    run(case, '--overwrite', source=('--gpkg', str(gpkg)))
    assert sorted(p.name for p in case['out'].iterdir()) == ['cat-10', 'cat-11']


def test_gpkg_matches_geojson_output(case):
    run(case)
    ref = (case['out'] / 'cat-10' / 'siteinitial.dat').read_text()
    gpkg = make_gpkg(case, ['divides'])
    run(case, '--overwrite', source=('--gpkg', str(gpkg)))
    assert (case['out'] / 'cat-10' / 'siteinitial.dat').read_text() == ref


def test_gpkg_explicit_layer(case):
    gpkg = make_gpkg(case, ['catchments', 'nexus'])
    run(case, '--layer', 'catchments', source=('--gpkg', str(gpkg)))
    assert (case['out'] / 'cat-11' / 'control.dat').is_file()


def test_gpkg_ambiguous_layers_error(case, capsys):
    gpkg = make_gpkg(case, ['a', 'b'])
    with pytest.raises(SystemExit):
        run(case, source=('--gpkg', str(gpkg)))
    assert 'choose one with --layer' in capsys.readouterr().err


def test_gpkg_missing_layer_lists_available(case, capsys):
    gpkg = make_gpkg(case, ['divides'])
    with pytest.raises(SystemExit):
        run(case, '--layer', 'nope', source=('--gpkg', str(gpkg)))
    err = capsys.readouterr().err
    assert 'nope' in err and 'divides' in err


def test_non_polygon_layer_rejected(case, capsys):
    gpkg = make_gpkg(case, ['divides', 'nexus'])
    with pytest.raises(SystemExit):
        run(case, '--layer', 'nexus', source=('--gpkg', str(gpkg)))
    assert 'polygons' in capsys.readouterr().err


def test_layer_with_geojson_rejected(case, capsys):
    with pytest.raises(SystemExit):
        run(case, '--layer', 'divides')
    assert '--layer only applies' in capsys.readouterr().err


def test_ids_filter_works_with_gpkg(case):
    gpkg = make_gpkg(case, ['divides'])
    run(case, '--ids', 'cat-11', source=('--gpkg', str(gpkg)))
    assert [p.name for p in case['out'].iterdir()] == ['cat-11']


# ---- slope/aspect from a DEM, placeholder constants ---------------------------------------------

def write_dem(path, fn, n=80, res=50.0, crs=5070, x0=X0 - 250, y0=Y0 + 1000):
    """Write a DEM whose elevation is fn(row, col) on an n x n grid (row 0 is the north edge)."""
    rows, cols = np.mgrid[0:n, 0:n]
    with rasterio.open(path, 'w', driver='GTiff', height=n, width=n, count=1, dtype='float32', crs=crs,
                       transform=from_origin(x0, y0, res, res), nodata=-9999) as dst:
        dst.write(fn(rows, cols).astype('float32'), 1)


@pytest.mark.parametrize('name,fn,aspect', [
    ('rises_east', lambda r, c: 5.0 * c, 270.0),      # faces west
    ('rises_west', lambda r, c: -5.0 * c, 90.0),      # faces east
    ('rises_north', lambda r, c: -5.0 * r, 180.0),    # faces south (row 0 is north)
    ('rises_south', lambda r, c: 5.0 * r, 0.0),       # faces north
])
def test_slope_aspect_of_a_plane(tmp_path, name, fn, aspect):
    write_dem(tmp_path / 'dem.tif', fn, res=50.0)
    slope, asp, _, _ = builder.slope_aspect_from_dem(tmp_path / 'dem.tif')
    assert slope[10:70, 10:70] == pytest.approx(np.degrees(np.arctan(5.0 / 50.0)), abs=1e-4)
    assert asp[10:70, 10:70] == pytest.approx(aspect, abs=1e-3)


def test_flat_dem_gives_zero_slope_and_aspect(tmp_path):
    write_dem(tmp_path / 'dem.tif', lambda r, c: np.full(r.shape, 100.0))
    slope, asp, _, _ = builder.slope_aspect_from_dem(tmp_path / 'dem.tif')
    assert slope.max() == 0 and asp.max() == 0


def test_dem_nodata_becomes_nan_around_the_hole(tmp_path):
    write_dem(tmp_path / 'dem.tif', lambda r, c: np.where((r == 40) & (c == 40), -9999, 5.0 * c))
    slope, _, _, _ = builder.slope_aspect_from_dem(tmp_path / 'dem.tif')
    assert np.isnan(slope[39:42, 39:42]).all() and np.isfinite(slope[10, 10])


def test_geographic_dem_uses_metres(tmp_path):
    res = 0.0001  # degrees; at 40 N one cell is about 8.5 m east-west
    write_dem(tmp_path / 'dem.tif', lambda r, c: 1.0 * c, res=res, crs=4326, x0=-111.0, y0=40.0)
    slope, asp, _, _ = builder.slope_aspect_from_dem(tmp_path / 'dem.tif')
    dx = res * 111320.0 * np.cos(np.radians(40.0 - 40 * res))
    assert slope[40, 40] == pytest.approx(np.degrees(np.arctan(1.0 / dx)), rel=0.01)
    assert asp[40, 40] == pytest.approx(270.0, abs=1e-3)


def test_builder_dem_writes_slope_and_aspect_grids(case):
    write_dem(case['tmp'] / 'dem.tif', lambda r, c: 5.0 * c)
    run(case, '--dem', case['tmp'] / 'dem.tif')
    d = case['out'] / 'cat-10'
    with xr.open_dataset(d / 'slope.nc') as s, xr.open_dataset(d / 'aspect.nc') as a, \
            xr.open_dataset(d / 'watershed.nc') as w:
        inside = w['watershed'].values == 1
        assert s['slope'].values[inside] == pytest.approx(np.degrees(np.arctan(0.1)), abs=1e-3)
        assert a['aspect'].values[inside] == pytest.approx(270.0)
    site = (d / 'siteinitial.dat').read_text()
    assert 'slope.nc slope' in site and 'aspect.nc aspect' in site


def test_dem_conflicts_with_slope_grid(case):
    write_dem(case['tmp'] / 'dem.tif', lambda r, c: 5.0 * c)
    write_tif(case['tmp'] / 'slope.tif', 3.0)
    with pytest.raises(SystemExit):
        run(case, '--dem', case['tmp'] / 'dem.tif', '--grid', f"slope={case['tmp'] / 'slope.tif'}")


def test_constant_grid_is_written_and_flagged(case, capsys):
    run(case, '--constant', 'hcan=12.5')
    with xr.open_dataset(case['out'] / 'cat-10' / 'hcan.nc') as ds, \
            xr.open_dataset(case['out'] / 'cat-10' / 'watershed.nc') as w:
        inside = w['watershed'].values == 1
        assert ds['hcan'].values[inside] == pytest.approx(12.5)
        assert 'PLACEHOLDER' in ds.attrs['note']
    err = capsys.readouterr().err
    assert 'PLACEHOLDER constant grids in use' in err and 'hcan=12.5' in err


def test_constant_out_of_range_or_duplicate_rejected(case):
    with pytest.raises(SystemExit):
        run(case, '--constant', 'cc=1.5')
    with pytest.raises(SystemExit):
        run(case, '--constant', 'foo=1')
    with pytest.raises(SystemExit):
        run(case, '--constant', 'LAI=3')  # LAI already given by --lai


def test_synthetic_fills_only_missing_grids(case, capsys):
    run(case, '--synthetic')  # --lai is supplied by the helper and must be kept
    d = case['out'] / 'cat-10'
    assert all((d / f'{n}.nc').exists() for n in ('LAI', 'cc', 'hcan', 'slope', 'aspect'))
    with xr.open_dataset(d / 'LAI.nc') as lai, xr.open_dataset(d / 'cc.nc') as cc, \
            xr.open_dataset(d / 'watershed.nc') as w:
        inside = w['watershed'].values == 1
        assert lai['LAI'].values[inside] == pytest.approx(2.0) and 'note' not in lai.attrs  # real raster (2.0)
        assert cc['cc'].values[inside] == pytest.approx(0.5)
        assert 'PLACEHOLDER' in cc.attrs['note']
    assert 'cc=0.5' in capsys.readouterr().err and 'LAI=' not in capsys.readouterr().err


def test_synthetic_alone_runs_without_any_raster(case):
    run(case, '--synthetic', lai=False)
    assert (case['out'] / 'cat-11' / 'aspect.nc').exists()


# ---- coordinates ------------------------------------------------------------------------------

@pytest.mark.parametrize('scalar_only', [False, True])
def test_non_finite_coordinates_are_an_error(case, monkeypatch, scalar_only):
    """PROJ gives inf without an error, e.g. with PROJ_NETWORK=ON and no access to its server."""
    class NoGrids:
        @staticmethod
        def from_crs(*args, **kwargs):
            return NoGrids()

        def transform(self, x, y):
            value = np.inf if np.ndim(x) == 0 or not scalar_only else 40.0
            return np.full(np.shape(x), value)[()], np.full(np.shape(y), value)[()]

    monkeypatch.setattr(builder, 'Transformer', NoGrids)
    with pytest.raises(ValueError, match='cat-10.*PROJ_NETWORK=OFF'):
        run(case)
    assert not (case['out'] / 'cat-10').exists()  # nothing half-written
