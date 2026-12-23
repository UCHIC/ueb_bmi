# ngen data preparation for UEB

Generates the per-catchment files UEB needs to run as a `bmi_c++` module inside
[ngen](https://github.com/NOAA-OWP/ngen): `control.dat`, `param.dat`, `siteinitial.dat`,
`inputcontrol.dat`, `outputcontrol.dat`, and gridded NetCDFs (`watershed.nc`, `latitude.nc`,
`longitude.nc`, and static grids such as `LAI.nc`, `cc.nc`, `hcan.nc`, `slope.nc`, `aspect.nc`).

Tool: `build_ueb_config_grids.py` (default templates in `ueb_templates/`). Items marked
**(planned)** are not implemented yet.

## Install

Python 3.9+ is needed. Use an isolated environment: geopandas, rasterio and netCDF4 bring
compiled GDAL/PROJ/HDF5 libraries that can clash with a system Python, and the builder needs
`geopandas>=1.0`.

**Recommended: [uv](https://docs.astral.sh/uv/)**

```bash
cd <repo>/ngen_data_prep
uv venv --python 3.11 && source .venv/bin/activate
uv pip install -r requirements.txt     # use requirements-dev.txt to also run the tests
```

or run once without creating an environment yourself (use the full path to the script when
calling it from the ngen run directory):

```bash
uv run --python 3.11 --no-project --with-requirements <repo>/ngen_data_prep/requirements.txt \
    python <repo>/ngen_data_prep/build_ueb_config_grids.py --help
```

**Alternative: venv + pip**

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt        # or requirements-dev.txt for the tests
```

**conda/mamba**: if pip cannot install rasterio or geopandas (some HPC systems), create an
environment from conda-forge with the packages listed in `requirements.txt`.

The Quick start below assumes the environment is active (`python` is its interpreter).

## Quick start

`<repo>` below is this repository. Inside an ngen checkout it is `extern/ueb-bmi`, so the tool is at
`extern/ueb-bmi/ngen_data_prep/` and no separate clone is needed.

Run one command from the ngen run directory. Every path written into the UEB files is relative to
the current directory (`--project-root` of the builder).

```bash
cd <ngen run dir>
python <repo>/ngen_data_prep/ueb_ngen_prep.py \
    --gpkg config/catchments.gpkg --forcing forcings/forcings.nc \
    --grid LAI=spatial/lai.tif --grid cc=spatial/cc.tif --grid hcan=spatial/hcan.tif \
    --start 2010-12-01 --end 2011-01-31T23 --ueb-lib <path to libbmiuebcxx.so>
```

It runs three steps in order and stops at the first failure; the time range is given once:

1. `build_ueb_config_grids.py` writes `config/cat_config/ueb/<id>/...` and creates `outputs/ngen/<id>/`.
2. `add_daily_temperature.py` writes `forcings/forcings_tminmax.nc` (see Daily Tmin/Tmax).
3. `generate_realization.py` writes `realization_ueb.json` and the run file `ngen-run.json`, and prints
   the `ngen` command (see Realization).

Wrapper options: `--layer`, `--ids a,b`, `--dt` (hours, default 1), `--resolution` (m, default 250),
`--day-utc-offset` (Tmin/Tmax day boundary, e.g. `-7`), `--skip-tminmax` (forcing already has
Tmin/Tmax), `--tminmax-output`, `--realization-output`, `--run-file` (default `ngen-run.json`),
`--overwrite`. Any other option, such as
`--fill-gaps`, `--irad` or `--resampling`, is passed to step 1. The three scripts also work on their
own (for example to redo only Tmin/Tmax with a different day boundary); their sections below show
the individual commands.

### Time range

UEB takes its start/end/time step from `control.dat`, not from the ngen realization (the current
`src/bmi` code has no ngen time override), so `--start/--end/--dt` must match the realization's
`time` block. Without them the template's dates are kept and the builder warns. The number of model
steps is `ceil((end - start) / dt)`.

`--utc-offset` defaults to 0 because ngen/AORC forcing is UTC (the old template used -7, which
shifts solar geometry by 7 hours).

### Daily Tmin/Tmax

```bash
python <repo>/ngen_data_prep/add_daily_temperature.py \
    --forcing forcings/forcings.nc --output forcings/forcings_tminmax.nc --utc-offset 0
```

For every catchment and calendar day it takes the minimum and maximum of `TMP_2maboveground` and
writes them at each hourly step of that day as `TMIN_2maboveground` and `TMAX_2maboveground` (same
unit as the source, K for AORC; ngen converts to degC). The input file is never modified. Then
point the realization's forcing `path` at the new file and map `"Tmin": "TMIN_2maboveground"`,
`"Tmax": "TMAX_2maboveground"` in `variables_names_map`.

- Days are UTC days by default, matching `--utc-offset 0` of the builder. Use `--utc-offset -7` to
  use Utah local days. The first and last day may be partial and use the hours available (the tool
  says how many); avoid running UEB on a partial last day.
- Other options: `--temperature-var` for a different source variable, `--overwrite`.
- Checked in ngen on 3 catchments for two months: the "Invalid supplied temperature range"
  warnings disappear and peak SWE changes by a few percent compared with the 8 degC fallback.

### Realization

```bash
python <repo>/ngen_data_prep/generate_realization.py \
    --ueb-lib <path to libbmiuebcxx.so as ngen sees it> \
    --forcing forcings/forcings_tminmax.nc \
    --gpkg config/catchments.gpkg --output realization_ueb.json
```

Run it from the ngen run directory. By default it writes a realization with one explicit UEB
`bmi_c++` entry per catchment found under `config/cat_config/ueb/` (or `--ids`), with the
`variables_names_map` for all ten UEB inputs (Tmin/Tmax point at the variables from
`add_daily_temperature.py`).

With `--global` (also accepted by `ueb_ngen_prep.py`) it writes instead a single `global` entry: a
`bmi_multi` formulation whose one UEB module has
`init_config: ./config/cat_config/ueb/{{id}}/control.dat`. ngen replaces `{{id}}` with each
catchment's id, so the file does not grow with the number of catchments, and `ngen_bmi.Project`
finds UEB in it (it looks in `global` only). The outer formulation repeats `model_type_name`,
`main_output_variable` and `output_variables`, so the output CSVs have the same columns as with
per-catchment entries. ngen then runs UEB on every catchment it is given, so each one needs its
`config/cat_config/ueb/<id>/` folder; the checks below still cover the catchments found or given
with `--ids`.

With `--run-file ngen-run.json` (`ueb_ngen_prep.py` always passes it) it also writes the run file
that `ngen_bmi` reads (`Project.from_run`, `ngen-bmi plugin run`): the realization, the GeoPackage
(`--gpkg` is then required) and the catchments with the nexuses they drain to: `"all"` when the
realization covers every catchment of the GeoPackage, otherwise the list. Paths are written as given; `ngen_bmi` takes relative ones from the run file's folder.

- Start, end and step come from the catchments' `control.dat`, so the realization cannot disagree
  with the UEB files. It stops if catchments differ.
- The global entry is a `bmi_multi` rather than a plain `bmi_c++` because ngen expands `{{id}}`
  in `init_config` only for modules nested in a `bmi_multi`, not for a global single-module
  formulation.
- It checks the forcing file (Tmin/Tmax variables, the catchment ids, date coverage) and that
  `outputs/ngen/<id>/` exists, prints warnings, and prints the `ngen` command. With `--gpkg` it
  includes the nexuses the catchments drain to; a subset run without them stops with "Can not
  release water from an empty nexus".
- The output covers UEB only (`SWIT` main output, plus `SWE_kg_m2`). To chain PET/CFE, copy the
  generated module block into your multi-module realization.
- ngen must be able to load the library without `LD_LIBRARY_PATH`; otherwise it fails at load
  with, for example, `libboost_serialization.so.x not found`. `scripts/build_for_ngen.sh` gives the
  library an RPATH to its Boost, EWTS and MPI, so that Boost does not have to be ngen's (see
  "Installing UEB for an existing ngen" in the top-level README). Tested: 3 catchments, two months,
  with no temperature-range warnings.

### Static grids

LAI, canopy cover (`cc`, fraction 0-1), canopy height (`hcan`, m), `slope` and `aspect` (degrees)
are listed in **`siteinitial.dat`** (not `inputcontrol.dat`). They must cover the catchments'
extent; the builder resamples them onto each catchment's grid (`--resampling`, default bilinear).

- Inputs: GeoTIFF, or 2-D NetCDF with x/y or lon/lat and a resolvable CRS
  (`--grid NAME=PATH[::VARIABLE]`; `--time-index N` picks one time slice, time is never averaged).
- GeoTIFF scale/offset are applied. Values outside plausible ranges (LAI 0-15, `cc` 0-1,
  `hcan` 0-100, slope 0-90, aspect 0-360) are rejected; this usually means a unit or scale problem.
- Aspect is always resampled with nearest neighbour (it wraps at 360), and flat cells flagged `-1`
  become 0. Compute slope/aspect on the native DEM before passing them in.
- Nodata inside a catchment is an error because UEB ignores `_FillValue` and would feed -9999 into
  the physics. `--fill-gaps` interpolates gaps up to 100 cells from valid data and fails beyond that.
- **Slope and aspect from a DEM:** `--dem dem.tif` derives both on the DEM's native grid (Horn's 3x3
  method, as GDAL does), then resamples them like any other grid (aspect nearest-neighbour). Aspect
  is the compass bearing the slope faces, clockwise from north; flat cells are 0. A DEM in
  degrees is handled (cell size converted to metres), but a projected DEM is preferable. The DEM is
  read whole, so clip it to the study area first. Cells with no elevation become nodata, which is
  an error inside a catchment unless `--fill-gaps`. `--dem` cannot be combined with `--grid slope=`
  or `--grid aspect=`.
- **Placeholders for testing the chain:** `--constant NAME=VALUE` (repeatable; LAI, cc, hcan,
  slope, aspect) writes a uniform grid, and `--synthetic` fills every grid you did not supply with
  LAI 2, cc 0.5, hcan 10 m, slope 0, aspect 0. Each use prints a `PLACEHOLDER` warning and marks the
  NetCDF with a `note` attribute. These runs only exercise the pipeline: results are not science.
  Real values always win over `--synthetic`.
- Automatic fetching of a DEM, canopy cover/height and LAI is **(planned)** and will be opt-in.


## Design decisions

Recorded so future readers know why the workflow looks the way it does.

1. **Tool location**: stays in this repository and is run by the user before ngen.
2. **Hydrofabric input**: subsetted GeoPackage via `--gpkg` (GeoJSON also supported via
   `--geojson`). The polygon layer is `divides` by default (or the only layer in the file); pick
   another with `--layer`. A layer that is not polygons is rejected with a pointer to `--layer`.
   The file needs a CRS and a `divide_id` (`cat-*`) or `id` (`wb-*`) column.
3. **Static grids**: user-supplied rasters first; fetching/deriving them is **(planned)** and opt-in.
4. **Forcings**: ngen supplies all forcings through BMI. This tool does not produce forcing files,
   except as noted in decision 6.
5. **Multi-cell catchments report an area mean** (decided). UEB simulates every active grid cell,
   but ngen sees one value per catchment, so `GetValuePtr` returns the mean over active cells
   (`outputAreaMean()` in `src/bmi/bmi_ueb.cxx`). Earlier code returned only the first active cell.
   Checked on a 12-cell case: it matches the mean of UEB's per-cell NetCDF output to float
   precision. There is no automated test for it yet. **Use a BMI library built with this change**;
   without it, multi-cell catchments report a single cell.
6. **Tmin/Tmax are derived from the hourly temperature** (decided; this replaces the earlier plan
   to read `TMIN`/`TMAX` CSV columns). UEB has ten BMI inputs including `Tmin` and `Tmax` (daily
   minimum/maximum air temperature, degC), and ngen needs a provider for each. Hourly forcings
   such as AORC have no daily extrema, and mapping both to the hourly temperature makes
   `Tmax - Tmin = 0`, which UEB rejects at every step (it falls back to 8 degC). Run
   `add_daily_temperature.py` (below) to add them to the forcing NetCDF. The existing example
   realization maps only eight inputs and is out of date.
7. **Catchment folder names** follow ngen's `{{id}}` expansion (`cat-*`); `--id-style wb` gives
   `wb-*`. `--ids` accepts either form.
8. **Radiation**: `--irad` defaults to 2 (decided), so ngen supplies both `Qsi` and `Qli` and the
   realization should map both. The template's own value (1) is overridden.

## Builder safeguards

- **Size and memory.** `--max-cells` (default 500 active cells per catchment). Unless the BMI is
  built with `UEB_SUPPRESS_OUTPUTS`, UEB keeps `cells x 70 outputs x steps x 4 bytes` in memory per
  catchment (e.g. 500 cells for one hourly year is about 1.2 GB; 2000 cells is about 4.9 GB). The
  builder prints an estimate when the time range is known. Use a coarse `--resolution` (e.g. 250 m).
- **Outputs.** `--output-vars` (default `SWIT SWE SWISM`; `all` keeps the template's 66) controls
  only which NetCDF files UEB writes at the end. It does **not** reduce memory, and the BMI can
  still return any of its output variables.
- **Point output.** The template's `0 0` point-output cell is usually padding outside the
  catchment mask; point it at an active cell, as the cell indices are (y, x) in the generated grid.
- **IDs.** `--ids` typos are an error; folder names must not contain whitespace (UEB's control
  parser splits on it).

## Templates

`ueb_templates/` holds the working files copied per catchment. They are newer than the copies under
`examples/bmi_test/data/ueb/` (they include the `Tmin`/`Tmax` and `Zw` records), so the example files
are the stale ones. The templates have the record counts the C++ parsers read by position
(32 site variables, 13 forcings, 33 parameters); a test pins this.

### inputcontrol.dat

- Forcing entries of type 2 or 3 need no file; ngen's `SetValue` overwrites the value. Types 0/1
  read files at start-up and must not be used for ngen runs.
- `v` and `RH` must stay type 3 (derived from `uebu2d`/`uebv2d`/`qair`).
- With `irad=1` UEB computes long-wave radiation itself, so mapping `Qli` has no effect; the builder
  defaults to `irad=2` so ngen's `Qli` is used.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest tests
```

The suite is pure Python (no UEB build, no network). It covers naming, `control.dat` rewriting,
the safeguards above (nodata/gap filling, scale factors, plausible ranges, aspect handling, cell cap),
NetCDF sources, slope/aspect from a DEM, placeholder grids, coordinate modes, GeoPackage input, `outputcontrol.dat` handling, and the daily
Tmin/Tmax tool, realization generator and the one-command wrapper.

### Integration test (optional)

`tests/test_integration_ueb.py` builds a small two-catchment case with the real tool (DEM-derived
slope/aspect plus placeholder grids) and runs the compiled UEB (`run_bmiuebcxx`) on it. It checks
that UEB initialises from the generated files, steps through the whole period and writes outputs
whose shape matches the generated grid. It is skipped unless you point it at a build that can run
on your machine (same OS/architecture, with Boost and netCDF available), for example inside the
devcontainer:

```bash
UEB_RUN_BMI=<repo>/cmake_build/src/run_bmiuebcxx python -m pytest tests/test_integration_ueb.py
```

It does not check physics (the standalone driver supplies no forcing) or the ngen area mean; those
were checked by hand in ngen and still need an ngen-based test. A UEB build made on macOS cannot
run on Linux and vice versa. Tested in the ngen container against a UEB built there. Note that UEB
segfaults, rather than reporting an error, when a grid file named in `siteinitial.dat` is missing.

## Checking a change in ngen (manual recipe)

There is no automated ngen test (it needs an ngen build, a UEB library that loads in it and a real
hydrofabric, which is too much to maintain). When you change the tool, `src/bmi` or the realization
generator, repeat this check on a few catchments. It takes a few minutes.

1. **Build the UEB library where ngen runs** with `scripts/build_for_ngen.sh` (see "Installing UEB
   for an existing ngen" in the top-level README). In the ngen devcontainer, reusing its Boost and
   its EWTS and bmi-cxx checkouts:

   ```bash
   <repo>/scripts/build_for_ngen.sh BOOST_ROOT=/opt/boost-built EWTS_SRC=<ngen>/extern/ewts \
       BMICXX_INCLUDE_DIRS=<ngen>/extern/bmi-cxx      # -> ~/.local/ueb/lib/libbmiuebcxx.so
   ```

2. **Make a run directory** (a copy, not the ngen checkout) holding the hydrofabric GeoPackage, the
   forcing NetCDF, and your rasters, then prepare three catchments:

   ```bash
   python <repo>/ngen_data_prep/ueb_ngen_prep.py --gpkg config.gpkg --forcing forcings/forcings.nc \
       --dem dem.tif --synthetic --start 2010-12-01 --end 2011-01-31T23 \
       --ueb-lib ~/.local/ueb/lib/libbmiuebcxx.so --ids cat-2861379,cat-2861380,cat-2861387
   ```

   The forcing must cover the dates, and the realization's dates come from `control.dat`. The tool
   prints the `ngen` command, including the nexuses the catchments drain to.

3. **Run ngen** from the run directory with that command, e.g.
   `ngen config.gpkg "cat-a,cat-b" config.gpkg "nex-x,nex-y" realization_ueb.json`.

4. **Check**:
   - ngen exits 0, the log has no "Invalid supplied temperature range" lines, and
     `outputs/ngen/<cat>.csv` has one row per step.
   - The CSV SWE equals the mean of UEB's per-cell output over the active cells (this verifies the
     area-mean return value). The per-cell `SWE.nc` is in metres with one extra leading time (the
     initial state), so compare the first rows with a factor of 1000:

     ```python
     import numpy as np, pandas as pd, xarray as xr
     cat = "cat-2861379"
     csv = pd.read_csv(f"outputs/ngen/{cat}.csv")
     cells = xr.open_dataset(f"outputs/ngen/{cat}/SWE.nc")["SWE"]            # (y, x, time), m
     inside = xr.open_dataset(f"config/cat_config/ueb/{cat}/watershed.nc")["watershed"].values == 1
     mean = cells.values[inside].mean(axis=0)
     n = len(csv)
     print(np.abs(csv.SWE_kg_m2.values - 1000 * mean[:n]).max())            # expect < 0.01 kg/m2
     ```

   With `--synthetic` the cells in a catchment differ only through the DEM slope/aspect, so use real
   rasters if you need meaningful spatial results.

5. **Optionally, check `--global`**: write a second realization with
   `generate_realization.py ... --global --output realization_ueb_global.json`. Copy the first
   run's `outputs/ngen/*.csv` aside, run ngen with the new realization, and compare the CSVs with
   pandas. They should have the same columns and values.

In the ngen container this was run with the ngen repo untouched: build and run under `/tmp`, and the
data copied there.

## Known gaps

Static-grid fetching, chaining PET/CFE in the generated realization, and an ngen-based test of the area mean
(the standalone integration test above does not cover it) are still to do. A catchment too small for the chosen `--resolution`
fails with "no active cell centers" rather than falling back to the centroid cell.
