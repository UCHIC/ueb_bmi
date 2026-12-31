#!/usr/bin/env python3
"""Build catchment-specific UEB grids and configs from a hydrofabric GeoPackage or GeoJSON.
Dependencies: see requirements.txt (geopandas>=1.0, rasterio, xarray, netCDF4, numpy, pyproj).
Each catchment gets a directory named for its ngen id: cat-<N> by default (from `divide_id`,
or converted from `id`=wb-<N>); use --id-style wb for wb-<N>.
Run it from the ngen run directory (or pass --project-root / absolute --output): every path
written into the UEB files is relative to the project root, e.g. ./config/cat_config/ueb/cat-1/.
Examples (paths are illustrative):
 python <repo>/ngen_data_prep/build_ueb_config_grids.py --gpkg config/catchments.gpkg \
    --template-dir <repo>/ngen_data_prep/ueb_templates --resolution 250 \
    --start 2015-12-01 --end 2015-12-30T23 --dt 1 \
    --grid LAI=spatial/lai.tif --grid cc=spatial/cc.tif
 python <repo>/ngen_data_prep/build_ueb_config_grids.py --geojson config/catchments.geojson \
    --template-dir <repo>/ngen_data_prep/ueb_templates --resolution 250 \
    --grid LAI=spatial/lai.nc::LAI --grid slope=spatial/slope.nc::slope --overwrite
The hydrofabric is read from --gpkg (layer 'divides' unless --layer says otherwise) or --geojson.
Input --grid format is OUTPUT_VARIABLE=SOURCE_PATH[::SOURCE_VARIABLE].
Supported inputs: GeoTIFF or other rasterio raster; regular, rectilinear 2D
NetCDF with x/y or lon/lat coordinates and a resolvable CRS. If a NetCDF
contains time, specify --time-index N (one snapshot, default 0); this tool
intentionally does not silently aggregate time series.

This builder does NOT create AORC forcings, nexus/catchment files, or a
realization. Use a working ngen realization with init_config
'./config/cat_config/ueb/{{id}}/control.dat'.
"""

import argparse
from collections import OrderedDict
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
import re
import sys

import geopandas as gpd
import numpy as np
import rasterio
import xarray as xr
from shapely import make_valid
from pyproj import CRS as PyCRS, Transformer
from rasterio.crs import CRS as RioCRS
from rasterio.features import rasterize
from rasterio.fill import fillnodata
from rasterio.transform import from_origin
from rasterio.warp import reproject, Resampling

FILL_MAX_DISTANCE_PX = 100  # --fill-gaps search radius, in grid cells
# Plausible ranges (inclusive); a value outside them almost always means a unit or scale problem.
VALID_RANGES = {'LAI': (0.0, 15.0), 'cc': (0.0, 1.0), 'hcan': (0.0, 100.0),
                'slope': (0.0, 90.0), 'aspect': (0.0, 360.0)}
BYTES_PER_OUTPUT_VALUE = 4
NUM_UEB_OUTPUTS = 70
NODATA_F = np.float32(-9999.0)
NODATA_I = np.int32(-2147483648)
TEMPLATE_FILES = ('control.dat', 'siteinitial.dat', 'param.dat', 'inputcontrol.dat', 'outputcontrol.dat')
SUPPORTED_SITE_NAMES = {
    'lai': 'LAI', 'cc': 'cc', 'hcan': 'hcan', 'slope': 'slope',
    'aspect': 'aspect', 'latitude': 'latitude', 'longitude': 'longitude',
}
UNIT_DEFAULTS = {
    'LAI': '1', 'cc': '1', 'hcan': 'm', 'slope': 'degrees',
    'aspect': 'degrees', 'latitude': 'degrees_north',
    'longitude': 'degrees_east',
}


# Placeholder values used by --synthetic for any static grid that was not supplied.
SYNTHETIC_DEFAULTS = {'LAI': 2.0, 'cc': 0.5, 'hcan': 10.0, 'slope': 0.0, 'aspect': 0.0}


def parse_constant(text):
    """Parse a --constant NAME=VALUE argument into (canonical name, float), checking the plausible range."""
    name, sep, value = text.partition('=')
    canonical = next((k for k in SYNTHETIC_DEFAULTS if k.lower() == name.strip().lower()), None)
    if not sep or canonical is None:
        raise argparse.ArgumentTypeError(f"--constant expects NAME=VALUE with NAME in {sorted(SYNTHETIC_DEFAULTS)}")
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f'--constant {canonical}: {value!r} is not a number') from exc
    lo, hi = VALID_RANGES[canonical]
    if not (lo <= number <= hi):
        raise argparse.ArgumentTypeError(f'--constant {canonical}={number:g} is outside {lo:g}..{hi:g}')
    return canonical, number


def slope_aspect_from_dem(path):
    """Return (slope_deg, aspect_deg, transform, crs) from a DEM on its native grid (Horn 3x3 method).

    Aspect is the compass bearing the slope faces (clockwise from north, 0-360); flat cells get 0.
    Cells that are, or touch, DEM nodata are NaN. A geographic DEM is handled by converting degrees to metres.
    """
    with rasterio.open(path) as src:
        if src.crs is None:
            raise ValueError(f'DEM lacks CRS: {path}')
        z = src.read(1).astype(np.float64)
        if src.nodata is not None:
            z[z == src.nodata] = np.nan
        transform, crs = src.transform, src.crs
        bounds_top = src.bounds.top
    z[~np.isfinite(z)] = np.nan
    ny, nx = z.shape
    xres, yres = abs(transform.a), abs(transform.e)
    if crs.is_geographic:
        lat = bounds_top - (np.arange(ny) + 0.5) * yres
        dx = (xres * 111320.0 * np.cos(np.radians(lat)))[:, None]
        dy = yres * 110540.0
    else:
        dx, dy = xres, yres
    zp = np.pad(z, 1, mode='edge')
    a, b, c = zp[:-2, :-2], zp[:-2, 1:-1], zp[:-2, 2:]
    d, f = zp[1:-1, :-2], zp[1:-1, 2:]
    g, h, i = zp[2:, :-2], zp[2:, 1:-1], zp[2:, 2:]
    dz_east = ((c + 2 * f + i) - (a + 2 * d + g)) / (8 * dx)
    dz_north = ((a + 2 * b + c) - (g + 2 * h + i)) / (8 * dy)  # rows run north to south
    grad = np.hypot(dz_east, dz_north)
    slope = np.degrees(np.arctan(grad))
    aspect = np.degrees(np.arctan2(-dz_east, -dz_north)) % 360.0
    aspect[grad == 0] = 0.0
    no_elev = np.isnan(z)  # a cell without elevation has no slope either
    slope[no_elev] = np.nan
    aspect[no_elev] = np.nan
    return slope.astype(np.float32), aspect.astype(np.float32), transform, crs


def parse_grid(text):
    """Parse a --grid NAME=PATH[::VARIABLE] argument into (name, Path, variable or None)."""
    if '=' not in text:
        raise argparse.ArgumentTypeError('Use NAME=PATH or NAME=PATH::VARIABLE')
    target, source = text.split('=', 1)
    target, source = target.strip(), source.strip()
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', target) or not source:
        raise argparse.ArgumentTypeError('Invalid NAME=PATH grid specification')
    if '::' in source:
        source, variable = source.rsplit('::', 1)
    else:
        variable = None
    if not source or (variable is not None and not variable):
        raise argparse.ArgumentTypeError('Missing source path or variable')
    return target, Path(source), variable


def id_parts(row):
    """Return (prefix, suffix) for the catchment: ('zone', x) or ('cat'/'wb' collapsed to 'cat', N)."""
    raw = str(row.get('id') or '').strip()
    divide_id = str(row.get('divide_id') or '').strip()
    for text in (divide_id, raw):
        m = re.fullmatch(r'zone-([A-Za-z0-9_-]+)', text)
        if m:
            return 'zone', m.group(1)
    for text in (divide_id, raw):
        m = re.fullmatch(r'(?:cat|wb)-([A-Za-z0-9_-]+)', text)
        if m:
            return 'cat', m.group(1)
    raise ValueError(f'Cannot determine ID from id={raw!r}, divide_id={divide_id!r}')


def output_name(row, style='cat'):
    """Folder/ID name. ngen expands {{id}} to the catchment id (cat-*), so that is the default."""
    prefix, suffix = id_parts(row)
    if prefix == 'zone':
        return 'zone-' + suffix
    return f'{style}-{suffix}'


def id_aliases(row):
    """Return every spelling (cat-/wb-/zone- and raw id/divide_id) that --ids may use for this catchment."""
    prefix, suffix = id_parts(row)
    names = {f'zone-{suffix}'} if prefix == 'zone' else {f'cat-{suffix}', f'wb-{suffix}'}
    for key in ('id', 'divide_id'):
        val = str(row.get(key) or '').strip()
        if val:
            names.add(val)
    return names


def rel_to_root(path, root):
    """Return path as './relative/path' under the ngen run root; error if it lies outside the root."""
    path = Path(path).resolve()
    try:
        return './' + path.relative_to(root.resolve()).as_posix()
    except ValueError as exc:
        raise ValueError(f'Output path must be under project root {root}: {path}') from exc


def infer_crs(ds, da, path):
    """Work out the CRS of a NetCDF source from CF grid_mapping, CRS attributes or lon/lat coordinates."""
    # From CF grid_mapping variable, common CRS attributes, or geographic coordinates.
    candidates = [ds.attrs]
    mapping = da.attrs.get('grid_mapping')
    if mapping in ds.variables:
        candidates.insert(0, ds[mapping].attrs)
    for name in ('crs', 'spatial_ref'):
        if name in ds.variables:
            candidates.append(ds[name].attrs)
    for attrs in candidates:
        for key in ('spatial_ref', 'crs_wkt', 'wkt', 'crs', 'epsg_code'):
            if attrs.get(key):
                try:
                    return RioCRS.from_user_input(attrs[key])
                except Exception:
                    pass
        # CF parameters, for a metadata-compliant input without WKT
        try:
            if 'grid_mapping_name' in attrs:
                return RioCRS.from_wkt(PyCRS.from_cf(dict(attrs)).to_wkt())
        except Exception:
            pass
    coord_names = set(ds.coords)
    if ({'lon', 'lat'} <= coord_names) or ({'longitude', 'latitude'} <= coord_names):
        return RioCRS.from_epsg(4326)
    raise ValueError(f'No interpretable CRS found in NetCDF: {path}. Add CF grid_mapping/crs_wkt metadata.')


def load_nc_source(path, var, time_index):
    """Read one 2D variable (selecting time_index on extra dims) from a NetCDF file as a north-up array with its transform, CRS, nodata and units."""
    with xr.open_dataset(path, decode_cf=True) as ds:
        if var is None:
            candidates = [n for n, v in ds.data_vars.items() if v.ndim >= 2 and np.issubdtype(v.dtype, np.number)]
            if len(candidates) != 1:
                raise ValueError(f'{path}: specify ::VARIABLE; possible variables: {candidates}')
            var = candidates[0]
        if var not in ds.data_vars:
            raise ValueError(f'{path}: variable {var!r} not found')
        da = ds[var]
        for dim in list(da.dims):
            if dim not in ('x', 'y', 'lon', 'lat', 'longitude', 'latitude'):
                if da.sizes[dim] <= time_index:
                    raise ValueError(f'{path}: --time-index {time_index} outside dimension {dim}')
                da = da.isel({dim: time_index})
        xy_pairs = [('x','y'), ('lon','lat'), ('longitude','latitude')]
        xy = next(((x,y) for x,y in xy_pairs if x in da.dims and y in da.dims), None)
        if xy is None or da.ndim != 2:
            raise ValueError(f'{path}: requires rectilinear 2D x/y or lon/lat dimensions; got {da.dims}')
        xname, yname = xy
        x = np.asarray(ds[xname].values, dtype=float)
        y = np.asarray(ds[yname].values, dtype=float)
        if x.ndim != 1 or y.ndim != 1 or len(x) < 2 or len(y) < 2:
            raise ValueError(f'{path}: coordinate axes must be 1D with >=2 samples')
        dx = np.diff(x); dy = np.diff(y)
        if not (np.allclose(dx, dx[0], rtol=1e-5, atol=1e-6) and np.allclose(dy, dy[0], rtol=1e-5, atol=1e-6)):
            raise ValueError(f'{path}: nonuniform x/y coordinates require a prior raster reprojection')
        if dx[0] == 0 or dy[0] == 0:
            raise ValueError(f'{path}: zero coordinate step')
        src_crs = infer_crs(ds, da, path)
        array = np.asarray(da.transpose(yname,xname).values, dtype=np.float32)
        # Rasterio wants x ascending, y descending.
        if dx[0] < 0:
            x=x[::-1]; array=array[:,::-1]
        if dy[0] > 0:
            y=y[::-1]; array=array[::-1,:]
        dx=abs(float(dx[0])); dy=abs(float(dy[0]))
        source_transform = from_origin(x[0]-dx/2, y[0]+dy/2, dx, dy)
        units = da.attrs.get('units', '1')
        array[~np.isfinite(array)] = NODATA_F
        return array, source_transform, src_crs, float(NODATA_F), str(units)


def load_source(path, variable, time_index):
    """Read a GeoTIFF or NetCDF source once, on its native grid: (array, transform, crs, nodata, units)."""
    if path.suffix.lower() in ('.nc', '.nc4', '.cdf'):
        source, src_transform, src_crs, src_nodata, units = load_nc_source(path, variable, time_index)
    else:
        with rasterio.open(path) as src:
            if src.crs is None:
                raise ValueError(f'Raster lacks CRS: {path}')
            if src.count != 1 and variable is not None:
                try:
                    band = int(variable)
                except ValueError as exc:
                    raise ValueError('For multiband raster use ::BAND_NUMBER') from exc
            else:
                band = 1
            if band > src.count or band < 1:
                raise ValueError(f'{path}: band {band} outside 1..{src.count}')
            source = src.read(band, masked=False).astype(np.float32)
            src_transform, src_crs = src.transform, src.crs
            src_nodata = src.nodata
            # rasterio does not apply scale/offset on read (e.g. MODIS LAI stored as int with 0.1 scale).
            scale = src.scales[band-1] if src.scales else 1.0
            offset = src.offsets[band-1] if src.offsets else 0.0
            if scale != 1.0 or offset != 0.0:
                ok = np.isfinite(source) if src_nodata is None else (source != np.float32(src_nodata))
                source[ok] = source[ok] * np.float32(scale) + np.float32(offset)
                print(f'NOTICE: {path}: applied scale={scale:g} offset={offset:g}', file=sys.stderr)
            units = src.units[band-1] if src.units and src.units[band-1] else '1'
    if src_nodata is None:
        source[~np.isfinite(source)] = NODATA_F
        src_nodata = float(NODATA_F)
    return source, src_transform, src_crs, src_nodata, units


def resample_to(loaded, shape, transform, crs, method):
    """Resample a load_source() result onto the catchment grid (shape/transform/crs); return (array, units)."""
    source, src_transform, src_crs, src_nodata, units = loaded
    dst = np.full(shape, NODATA_F, dtype=np.float32)
    reproject(source=source, destination=dst, src_transform=src_transform,
              src_crs=src_crs, src_nodata=src_nodata, dst_transform=transform,
              dst_crs=crs, dst_nodata=float(NODATA_F), resampling=method)
    dst[~np.isfinite(dst)] = NODATA_F
    return dst, units


@lru_cache(maxsize=None)
def crs_attrs(crs):
    """CF grid-mapping attributes for crs; cached because every grid of every catchment shares one CRS."""
    pc = PyCRS.from_user_input(crs)
    wkt = pc.to_wkt()
    return {'grid_mapping_name': pc.to_cf().get('grid_mapping_name', 'unknown'), 'spatial_ref': wkt, 'crs_wkt': wkt}


def to_lonlat(trans, x, y, wb, inside=None):
    """Longitude and latitude of x, y. PROJ returns inf, not an error, when it cannot transform a point,
    and UEB would then return NaN for every step. ``inside`` limits the check to the active cells."""
    lon,lat=trans.transform(x,y)
    ok=np.isfinite(lon) & np.isfinite(lat)
    if not np.all(ok if inside is None else ok[inside]):
        raise ValueError(f'{wb}: PROJ could not compute latitude/longitude (it returned non-finite values). '
                         'If PROJ_NETWORK=ON and this machine cannot download from cdn.proj.org, set PROJ_NETWORK=OFF and rerun')
    return lon,lat


def write_grid(path, name, data, xs, ys, crs, unit, integer=False, note=None):
    """Write a 2D (y, x) grid to a CF-style NetCDF file with x/y coordinates and CRS metadata, as UEB expects."""
    dtype = np.int32 if integer else np.float32
    fill = NODATA_I if integer else NODATA_F
    ds = xr.Dataset({name:(('y','x'), np.asarray(data,dtype=dtype))},
                    coords={'x':np.asarray(xs,dtype=np.float32),'y':np.asarray(ys,dtype=np.float32)},
                    attrs={'Conventions':'CF-1.8','source':'UEB hydrofabric grid builder'})
    ds['x'].attrs.update(standard_name='projection_x_coordinate', units='m', long_name='x coordinate of projection')
    ds['y'].attrs.update(standard_name='projection_y_coordinate', units='m', long_name='y coordinate of projection')
    ds['crs'] = xr.DataArray(np.int32(0), attrs=dict(crs_attrs(crs)))
    ds[name].attrs.update(long_name=name, units=unit,grid_mapping='crs')
    if note: ds.attrs['note']=note
    ds.to_netcdf(path,format='NETCDF4',engine='netcdf4',encoding={
        name:{'dtype':np.dtype(dtype).name,'_FillValue':fill,'zlib':True,'complevel':3},
        'x':{'dtype':'float32','_FillValue':None},'y':{'dtype':'float32','_FillValue':None},
        'crs':{'_FillValue':None}})
    ds.close()


def read_hydrofabric(path, layer=None):
    """Read catchment polygons from a GeoPackage (choosing the layer) or any other vector file."""
    path = Path(path)
    if path.suffix.lower() == '.gpkg':
        names = [str(n) for n in gpd.list_layers(path)['name']]
        if layer is None:
            if 'divides' in names:
                layer = 'divides'
            elif len(names) == 1:
                layer = names[0]
            else:
                raise ValueError(f'{path}: several layers {names}; choose one with --layer')
        elif layer not in names:
            raise ValueError(f'{path}: layer {layer!r} not found; available layers: {names}')
        return gpd.read_file(path, layer=layer)
    if layer is not None:
        raise ValueError('--layer only applies to --gpkg input')
    return gpd.read_file(path)


def parse_datetime_arg(text):
    """'YYYY-MM-DD[THH[:MM]]' -> 'YYYY MM DD H.H' as UEB control.dat expects."""
    m = re.fullmatch(r'(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{1,2})(?::(\d{2}))?)?', text.strip())
    if not m:
        raise argparse.ArgumentTypeError(f'Bad datetime {text!r}; use YYYY-MM-DD or YYYY-MM-DDTHH')
    y, mo, d, h, mi = m.groups()
    hour = int(h or 0) + int(mi or 0) / 60.0
    if not (0 <= hour < 24):
        raise argparse.ArgumentTypeError(f'Hour out of range in {text!r}')
    return f'{int(y):04d} {int(mo):02d} {int(d):02d} {hour:.1f}'


def rewrite_control(template, directory, output_dir, root,
                    start=None, end=None, dt_hours=None, utc_offset=None):
    """Return control.dat text with file paths (and optionally start/end/dt/UTC offset) rewritten.

    Layout (positional, validated): 0 title; 1-4 param/site/input/output files; 5 aggregated
    output; 6 watershed file; 7 'watershed y x'; 8 start; 9 end; 10 dt (hours); 11 UTC offset.
    """
    lines=template.splitlines()
    if len(lines)<12:
        raise ValueError('control.dat template too short')
    if len(lines[7].split())!=3:
        raise ValueError(f'Unexpected control.dat layout; record 8 should be "<var> y x": {lines[7]!r}')
    prefix=rel_to_root(directory, root)
    paths=[f'{prefix}/{file}' for file in ('param.dat','siteinitial.dat','inputcontrol.dat','outputcontrol.dat')] + [
        f'{rel_to_root(output_dir,root)}/aggout.nc', f'{prefix}/watershed.nc']
    for p in paths:
        # UEB reads these with fscanf("%s"), so whitespace would split the path.
        if re.search(r'\s', p):
            raise ValueError(f'Whitespace in path is not supported by UEB control parser: {p!r}')
    lines[1:7]=paths
    lines[7]='watershed y x'
    if start is not None: lines[8]=start
    if end is not None: lines[9]=end
    if dt_hours is not None: lines[10]=f'{dt_hours:g}'
    if utc_offset is not None: lines[11]=f'{utc_offset:g}'
    return '\n'.join(lines)+'\n'


def rewrite_site(template, directory, root, grids, centroid, coord_mode):
    """Return siteinitial.dat text with gridded variables pointed at this catchment's NetCDFs and lat/lon set to grids or centroid constants."""
    lines=template.splitlines()
    # Each site record occupies 3 lines: label, type, value/path.
    prefix=rel_to_root(directory,root)
    seen=set()
    for idx, line in enumerate(lines):
        m=re.match(r'^\s*([A-Za-z][A-Za-z0-9_]*)\s*:',line)
        if not m: continue
        key=m.group(1).lower()
        if key not in SUPPORTED_SITE_NAMES: continue
        if idx+2>=len(lines): raise ValueError(f'Incomplete siteinitial.dat record {key}')
        seen.add(key)
        canonical=SUPPORTED_SITE_NAMES[key]
        if canonical in grids or (coord_mode == 'gridded' and canonical in ('latitude','longitude')):
            lines[idx+1]='1'
            lines[idx+2]=f'{prefix}/{canonical}.nc {canonical}'
        elif canonical in ('latitude','longitude'):
            lines[idx+1]='0'
            lines[idx+2]=f'{centroid[1] if canonical=="latitude" else centroid[0]:.7f}'
        # If an unspecified non-coordinate variable is gridded in the template,
        # it MUST be provided. Don't carry over a stale reference.
        elif lines[idx+1].strip()=='1':
            raise ValueError(f'Template needs {canonical}.nc but no --grid {canonical}=... supplied')
    if 'lai' not in seen: raise ValueError('Template siteinitial.dat missing lai record')
    missing={x.lower() for x in grids if x.lower() in SUPPORTED_SITE_NAMES}-seen
    if missing: raise ValueError(f'Site variables not found in template: {sorted(missing)}')
    return '\n'.join(lines)+'\n'


def count_steps(control_lines):
    """Number of model steps implied by control.dat start/end/dt, or None if unparsable."""
    try:
        def parse(rec):
            """Convert a 'YYYY MM DD H.H' control record to a datetime."""
            y, mo, d, h = rec.split()[:4]
            return datetime(int(y), int(mo), int(d)) + timedelta(hours=float(h))
        start, end, dt = parse(control_lines[8]), parse(control_lines[9]), float(control_lines[10].split()[0])
        return max(int(np.ceil((end - start).total_seconds() / 3600.0 / dt)), 0) + 1
    except (IndexError, ValueError):
        return None


def rewrite_param(template, irad):
    """Return param.dat text with the irad (radiation option) record optionally overridden."""
    lines=template.splitlines()
    idx=next((i for i,l in enumerate(lines) if re.match(r'^\s*irad\s*:',l)),None)
    if idx is None or idx+1>=len(lines): raise ValueError('param.dat template missing irad record')
    if irad is not None:
        lines[idx+1]=str(irad)
    value=int(lines[idx+1].split()[0])
    if value==1:
        print('NOTICE: irad=1: UEB computes long-wave itself, so a Qli mapping in the realization has no effect (use --irad 2 to use ngen Qli).',file=sys.stderr)
    return '\n'.join(lines)+'\n'


def rewrite_outputcontrol(template, output_dir, root, keep_vars=None):
    """Return outputcontrol.dat text with output paths moved to output_dir and NetCDF outputs limited to keep_vars."""
    # Drop trailing '//' comments (UEB ignores them; they would otherwise break integer parsing).
    lines=[l.split('//')[0].rstrip() for l in template.splitlines()]
    keep=None if keep_vars is None or 'all' in keep_vars else set(keep_vars)
    # Read record counts rather than blindly rewriting strings or comments.
    if len(lines)<4: raise ValueError('outputcontrol.dat template too short')
    try:
        npoint=int(lines[1].strip())
        nc_count_at=2+npoint
        nnc=int(lines[nc_count_at].strip())
    except (IndexError,ValueError) as exc:
        raise ValueError('Unexpected outputcontrol.dat structure') from exc
    prefix=rel_to_root(output_dir,root)
    for idx in range(2,2+npoint):
        fields=lines[idx].split()
        if len(fields)<3: raise ValueError(f'Invalid point-output record {lines[idx]!r}')
        fields[2]=prefix+'/'+Path(fields[2]).name
        lines[idx]=' '.join(fields)
    kept=[]
    for idx in range(nc_count_at+1,nc_count_at+1+nnc):
        if idx>=len(lines): raise ValueError('Truncated NC output listing')
        fields=lines[idx].split()
        if len(fields)<3: raise ValueError(f'Invalid nc-output record {lines[idx]!r}')
        fields[1]=prefix+'/'+Path(fields[1]).name
        if keep is None or fields[0] in keep:
            kept.append(' '.join(fields))
    if keep is not None:
        missing=keep-{k.split()[0] for k in kept}
        if missing: raise ValueError(f'--output-vars not in outputcontrol template: {sorted(missing)}')
    lines[nc_count_at]=str(len(kept))
    lines[nc_count_at+1:nc_count_at+1+nnc]=kept
    return '\n'.join(lines)+'\n'


def main():
    """Command-line entry point: build per-catchment UEB config files and grids from a hydrofabric file."""
    ap=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    src=ap.add_mutually_exclusive_group(required=True)
    src.add_argument('--gpkg', type=Path,help='Hydrofabric GeoPackage (e.g. a subset); catchments come from the --layer layer')
    src.add_argument('--geojson', type=Path,help='Hydrofabric catchment polygons as GeoJSON (or any other vector file)')
    ap.add_argument('--layer',help="GeoPackage layer holding the catchment polygons (default: 'divides', or the only layer)")
    ap.add_argument('--template-dir', type=Path, required=True,help='Directory containing WORKING control.dat, siteinitial.dat, param.dat, inputcontrol.dat, outputcontrol.dat')
    ap.add_argument('--output',type=Path,default=Path('config/cat_config/ueb'))
    ap.add_argument('--project-root',type=Path,default=Path('.'),help='ngen run root, default current directory')
    ap.add_argument('--resolution',type=float,default=100.0,help='Cell size in metres, e.g. 30, 100, 250')
    ap.add_argument('--epsg',type=int,default=5070,help='Target projected CRS, default EPSG:5070')
    ap.add_argument('--ids', nargs='+',help='Optional selection: divide_id cat-... or id wb-...; default all')
    ap.add_argument('--grid',action='append',type=parse_grid,default=[],metavar='NAME=PATH[::VAR]',help='Any static 2D NetCDF/GeoTIFF spatial variable; repeat as needed')
    ap.add_argument('--dem',type=Path,help='DEM GeoTIFF; slope and aspect (degrees) are derived on its native grid, then resampled. Clip it to the area first (it is read whole)')
    ap.add_argument('--constant',action='append',default=[],type=parse_constant,metavar='NAME=VALUE',help='PLACEHOLDER constant grid for LAI, cc, hcan, slope or aspect (repeat); not real data')
    ap.add_argument('--synthetic',action='store_true',help='PLACEHOLDER: fill every static grid not supplied with LAI=2, cc=0.5, hcan=10 m, slope=0, aspect=0. For testing the chain only')
    ap.add_argument('--lai',type=Path,help='Convenience alias for --grid LAI=FILE')
    ap.add_argument('--time-index',type=int,default=0,help='Time slice for multi-dimensional NetCDF sources (default 0)')
    ap.add_argument('--resampling',choices=('nearest','bilinear','average','cubic'),default='bilinear')
    ap.add_argument('--coordinate-mode',choices=('constant','gridded'),default='constant',help='siteinitial latitude/longitude: centroid constants (default) or generated 2D grids')
    ap.add_argument('--overwrite',action='store_true',help='Allow overwriting generated grids and *.dat (existing directories are otherwise protected)')
    ap.add_argument('--start',type=parse_datetime_arg,help='Model start, YYYY-MM-DD[THH]; written to control.dat (UEB does not take it from ngen)')
    ap.add_argument('--end',type=parse_datetime_arg,help='Model end, YYYY-MM-DD[THH]; step count is ceil((end-start)/dt), so match the realization')
    ap.add_argument('--dt',type=float,help='Time step in hours (control.dat), e.g. 1')
    ap.add_argument('--utc-offset',type=float,default=0.0,help='Hours offset of forcing time from UTC; default 0 because ngen/AORC forcing is UTC')
    ap.add_argument('--id-style',choices=('cat','wb'),default='cat',help='Folder name prefix; ngen {{id}} is cat-* for hydrofabric catchments (default)')
    ap.add_argument('--max-cells',type=int,default=500,help='Max active cells per catchment; default 500. UEB keeps cells x 70 outputs x timesteps x 4 bytes in memory (unless built with UEB_SUPPRESS_OUTPUTS)')
    ap.add_argument('--fill-gaps',action='store_true',help='Interpolate nodata cells inside the catchment from nearby valid cells instead of failing')
    ap.add_argument('--output-vars',nargs='+',default=['SWIT','SWE','SWISM'],help="UEB NetCDF output variables to keep in outputcontrol.dat (default SWIT SWE SWISM); use 'all' for the whole template list")
    ap.add_argument('--irad',type=int,choices=(0,1,2,3),default=2,help='param.dat irad (0=from Ta, 1=input Qsi, 2=input Qsi+Qli, 3=input Qnet). Default 2: ngen supplies Qsi and Qli.')
    args=ap.parse_args()
    if (args.start is None)!=(args.end is None): ap.error('--start and --end must be given together')
    if args.start is None:
        print('WARNING: --start/--end not given; control.dat keeps the template dates. UEB takes its time range from '
              'control.dat, so it must match the ngen realization.',file=sys.stderr)
    if args.dt is not None and args.dt<=0: ap.error('--dt must be positive')
    if args.resolution<=0 or not np.isfinite(args.resolution): ap.error('--resolution must be positive and finite')
    if args.max_cells<1: ap.error('--max-cells must be >= 1')
    if args.time_index<0: ap.error('--time-index must be >= 0')
    root=args.project_root.resolve()
    # All file paths are interpreted relative to the shell working directory.
    template_dir=args.template_dir.resolve(); output=args.output.resolve()
    templates={}
    for filename in TEMPLATE_FILES:
        path=template_dir/filename
        if not path.is_file(): ap.error(f'Missing UEB template: {path}')
        templates[filename]=path.read_text()
    requested=OrderedDict()
    for name,path,variable in args.grid:
        canonical=SUPPORTED_SITE_NAMES.get(name.lower(),name)
        if canonical in requested: ap.error(f'Duplicate --grid variable: {canonical}')
        if not path.is_file(): ap.error(f'Missing grid file: {path}')
        requested[canonical]=(path,variable)
    if args.lai:
        if 'LAI' in requested: ap.error('Use either --lai or --grid LAI=...')
        if not args.lai.is_file(): ap.error(f'Missing LAI file: {args.lai}')
        requested['LAI']=(args.lai,None)
    derived=OrderedDict()  # name -> load_source()-style tuple computed in memory (slope/aspect from --dem)
    if args.dem:
        if not args.dem.is_file(): ap.error(f'Missing DEM file: {args.dem}')
        for name in ('slope','aspect'):
            if name in requested: ap.error(f'Use either --dem or --grid {name}=...')
        try:
            slope,aspect,dem_transform,dem_crs=slope_aspect_from_dem(args.dem)
        except ValueError as exc:
            ap.error(str(exc))
        for name,arr in (('slope',slope),('aspect',aspect)):
            derived[name]=(np.where(np.isfinite(arr),arr,NODATA_F),dem_transform,dem_crs,float(NODATA_F),UNIT_DEFAULTS[name])
        print(f'NOTICE: slope and aspect derived from {args.dem} (Horn method, native grid).',file=sys.stderr)
    constants=OrderedDict()
    for name,value in args.constant:
        if name in requested or name in derived or name in constants: ap.error(f'{name} given more than once (--grid/--lai/--dem/--constant)')
        constants[name]=value
    if args.synthetic:
        for name,value in SYNTHETIC_DEFAULTS.items():
            if name not in requested and name not in derived and name not in constants: constants[name]=value
    if constants:
        print('WARNING: PLACEHOLDER constant grids in use, not real data: '+', '.join(f'{k}={v:g}' for k,v in constants.items())+
              '. Results only test the chain; supply real rasters (--grid/--lai/--dem) for science.',file=sys.stderr)
    for name in (*requested,*derived,*constants):
        if name.lower() in ('watershed','crs','x','y','latitude','longitude'):
            ap.error(f'{name} is generated or reserved; use --coordinate-mode gridded for latitude/longitude')
        if name not in SUPPORTED_SITE_NAMES.values():
            print(f'NOTICE: {name} is an extra NetCDF grid, not referenced by siteinitial.dat unless your UEB source supports it.',file=sys.stderr)
    crs=RioCRS.from_epsg(args.epsg)
    target=PyCRS.from_epsg(args.epsg)
    if not target.is_projected:
        ap.error('--epsg must identify a projected CRS with metre coordinates')
    axis_units=target.axis_info
    if axis_units and not all(a.unit_name.lower() in ('metre','meter','metres','meters') for a in axis_units[:2]):
        ap.error('Target EPSG coordinates must be measured in metres')
    source=args.gpkg or args.geojson
    try:
        gdf=read_hydrofabric(source,args.layer)
    except ValueError as exc:
        ap.error(str(exc))
    if gdf.crs is None: ap.error(f'{source}: CRS missing; cannot rasterize correctly')
    if 'id' not in gdf.columns and 'divide_id' not in gdf.columns:
        ap.error(f'{source}: needs id=wb-... or divide_id=cat-... columns')
    if not gdf.geom_type.isin(['Polygon','MultiPolygon']).all():
        ap.error(f'{source}: layer must contain polygons (got {sorted(set(gdf.geom_type))}); for a hydrofabric GeoPackage use --layer divides')
    gdf['_wb_id']=gdf.apply(lambda r: output_name(r,args.id_style),axis=1)
    gdf['_aliases']=gdf.apply(id_aliases,axis=1)
    if args.ids:
        chosen=set(args.ids)
        # Validate against the full table BEFORE filtering, otherwise typos pass silently.
        known=set().union(*gdf['_aliases'])
        if not chosen <= known:
            ap.error(f'Requested IDs not found in input: {sorted(chosen-known)}')
        gdf=gdf[gdf['_aliases'].apply(lambda names: bool(names & chosen))]
    if gdf.empty: ap.error('No catchments selected')
    gdf=gdf.to_crs(crs)
    trans=Transformer.from_crs(crs,'EPSG:4326',always_xy=True)
    # Read each source once on its native grid; each catchment then only reprojects a small window of it.
    sources=OrderedDict((name,load_source(path,variable,args.time_index)) for name,(path,variable) in requested.items())
    sources.update(derived)
    sources.update(constants)  # a float: PLACEHOLDER constant
    # Identical for every catchment: compute once (this also prints the irad NOTICE once).
    param_text=rewrite_param(templates['param.dat'],args.irad)
    res=args.resolution
    for wb,rows in gdf.groupby('_wb_id',sort=False):
        geom=rows.geometry.union_all()
        if not geom.is_valid: geom=make_valid(geom)
        if geom.is_empty: raise ValueError(f'Empty geometry for {wb}')
        left,bottom,right,top=geom.bounds
        xmin=np.floor(left/res)*res; xmax=np.ceil(right/res)*res
        ymin=np.floor(bottom/res)*res; ymax=np.ceil(top/res)*res
        width=int(round((xmax-xmin)/res)); height=int(round((ymax-ymin)/res))
        if width*height>15_000_000:
            raise ValueError(f'{wb}: grid {width}x{height} too large; use larger resolution')
        transform=from_origin(xmin,ymax,res,res)
        xs=xmin+(np.arange(width)+0.5)*res
        ys=ymax-(np.arange(height)+0.5)*res
        mask=rasterize([(geom,1)],out_shape=(height,width),transform=transform,fill=0,dtype='uint8',all_touched=False).astype(bool)
        if not mask.any(): raise ValueError(f'{wb}: no active cell centers, choose finer resolution')
        n_active=int(mask.sum())
        if n_active>args.max_cells:
            raise ValueError(f'{wb}: {n_active} active cells exceeds --max-cells {args.max_cells}; use a coarser --resolution or raise --max-cells')
        XX,YY=np.meshgrid(xs,ys)
        lons,lats=to_lonlat(trans,XX,YY,wb,inside=mask)
        centroid=geom.centroid; lon,lat=to_lonlat(trans,centroid.x,centroid.y,wb)
        dest=output/wb
        out_files=[dest/f for f in TEMPLATE_FILES]+[dest/f'{key}.nc' for key in ('watershed','latitude','longitude',*sources)]
        if not args.overwrite and any(path.exists() for path in out_files):
            raise FileExistsError(f'{dest} already has UEB files; rerun with --overwrite to replace them')
        out_dir=root/'outputs'/'ngen'/wb
        rel_to_root(dest,root)  # fail before writing anything outside the run root
        dest.mkdir(parents=True,exist_ok=True);out_dir.mkdir(parents=True,exist_ok=True)
        write_grid(dest/'watershed.nc','watershed',np.where(mask,1,NODATA_I),xs,ys,crs,'1',integer=True)
        for key,arr in (('latitude',lats),('longitude',lons)):
            write_grid(dest/f'{key}.nc',key,np.where(mask,arr,NODATA_F),xs,ys,crs,UNIT_DEFAULTS[key])
        for name,source in sources.items():
            # Aspect wraps at 360 deg, so interpolating it creates nonsense (359 and 1 -> 180): never interpolate.
            method=Resampling.nearest if name=='aspect' else getattr(Resampling,args.resampling)
            if name in constants:
                arr=np.full(mask.shape,source,dtype=np.float32); unit='1'
            else:
                arr,unit=resample_to(source,mask.shape,transform,crs,method)
            arr[~mask]=NODATA_F
            valid=mask & (arr!=NODATA_F)
            if not valid.any():
                raise ValueError(f'{wb}: {name} has no valid source pixels inside watershed')
            gaps=int((mask & ~valid).sum())
            if gaps:
                # UEB ignores _FillValue, so a nodata cell inside the catchment would feed -9999 into the physics.
                if not args.fill_gaps:
                    raise ValueError(f'{wb}: {name} has {gaps} nodata cell(s) inside the catchment; supply full coverage or use --fill-gaps')
                # Unfilled cells keep the nodata sentinel (never 0), so they can be detected below.
                filled=fillnodata(arr,mask=valid.astype('uint8'),max_search_distance=FILL_MAX_DISTANCE_PX)
                arr=np.where(mask,filled,NODATA_F).astype(np.float32)
                if np.any(mask & (arr==NODATA_F)) or not np.all(np.isfinite(arr[mask])):
                    raise ValueError(f'{wb}: {name} gaps could not be filled (further than {FILL_MAX_DISTANCE_PX} cells from valid data)')
                print(f'NOTICE: {wb}: filled {gaps} nodata cell(s) in {name}',file=sys.stderr)
            if name=='aspect' and np.any(mask & (arr<0)):
                # GIS tools flag flat cells with -1; UEB expects 0..360 degrees.
                print(f'NOTICE: {wb}: aspect <0 (flat cells) set to 0',file=sys.stderr)
                arr=np.where(mask & (arr<0),0.0,arr).astype(np.float32)
            if name in VALID_RANGES:
                lo,hi=VALID_RANGES[name]
                bad=mask & ((arr<lo)|(arr>hi))
                if np.any(bad):
                    raise ValueError(f'{wb}: {name} has {int(bad.sum())} value(s) outside {lo:g}..{hi:g} (range seen {float(arr[mask].min()):g}..{float(arr[mask].max()):g}); check units/scale factor')
            write_grid(dest/f'{name}.nc',name,arr,xs,ys,crs,UNIT_DEFAULTS.get(name,unit),
                       note='PLACEHOLDER constant, not real data' if name in constants else None)
        # Do not adjust working model parameters or forcing-control settings.
        (dest/'param.dat').write_text(param_text)
        (dest/'inputcontrol.dat').write_text(templates['inputcontrol.dat'])
        control_text=rewrite_control(templates['control.dat'],dest,out_dir,root,
                                     start=args.start,end=args.end,dt_hours=args.dt,utc_offset=args.utc_offset)
        (dest/'control.dat').write_text(control_text)
        steps=count_steps(control_text.splitlines())
        if steps:
            gb=n_active*NUM_UEB_OUTPUTS*steps*BYTES_PER_OUTPUT_VALUE/1e9
            print(f'{wb}: estimated UEB output buffers ~{gb:.2f} GB ({n_active} cells x {steps} steps; see README)',file=sys.stderr)
        (dest/'siteinitial.dat').write_text(rewrite_site(templates['siteinitial.dat'],dest,root,sources,(lon,lat),args.coordinate_mode))
        (dest/'outputcontrol.dat').write_text(rewrite_outputcontrol(templates['outputcontrol.dat'],out_dir,root,args.output_vars))
        print(f'{wb}: {width} x {height}, active={n_active}; resolution={res:g} m; files in {dest}')
    print('Complete. Next: add Tmin/Tmax to the forcing file (add_daily_temperature.py) and write the realization (generate_realization.py), or use ueb_ngen_prep.py for all steps.')

if __name__=='__main__':
    main()
