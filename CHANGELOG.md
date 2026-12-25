All notable changes to this project will be documented in this file.
We follow the [Semantic Versioning 2.0.0](http://semver.org/) format.

## Unreleased

### Added

- `ngen-plugin.json` and `ngen_plugin/parameters.json`: UEB as an ngen model plugin for
  `ngen_bmi` (build, prepare, set the 33 `param.dat` parameters, run). See "Installing as an ngen
  plugin" in the README.
- `ngen-plugin.json` `chain` section: UEB's `SWIT` supplies a downstream model's
  `atmosphere_water__liquid_equivalent_precipitation_rate`, so
  `ngen-bmi plugin prepare ueb --base <realization> --feed cfe` runs UEB -> CFE (-> t-route).
- `generate_realization.py --run-file` (passed by `ueb_ngen_prep.py`, default `ngen-run.json`):
  writes the ngen run file read by `ngen_bmi`, with the realization, the GeoPackage, and the
  catchments (`"all"` when they are every catchment of the GeoPackage, otherwise the list) with
  the nexuses they drain to.
- `scripts/build_for_ngen.sh`: builds UEB for an existing ngen without root (e.g. a JupyterHub
  server where ngen was installed by an administrator). It builds EWTS and UEB, with `USE_EWTS=ON`,
  into a user prefix (default `~/.local/ueb`); with `--with-boost` it also builds Boost. The library
  gets an RPATH to its Boost, EWTS and MPI, and the script checks with `ldd` that it loads without
  `LD_LIBRARY_PATH`. See "Installing UEB for an existing ngen (no root)" in the README.
- `generate_realization.py --global` (also on `ueb_ngen_prep.py`): writes a single global
  `bmi_multi` entry with `config/cat_config/ueb/{{id}}/control.dat` as the UEB module's
  `init_config`, instead of one entry per catchment.
- `ngen_data_prep/`: tool that prepares everything UEB needs to run in ngen from a hydrofabric
  GeoPackage (or GeoJSON). `ueb_ngen_prep.py` runs three steps: `build_ueb_config_grids.py` (per-catchment
  UEB files and grids, slope/aspect from a DEM, flagged placeholder grids), `add_daily_temperature.py`
  (daily `Tmin`/`Tmax` derived from hourly temperature) and `generate_realization.py` (ngen realization
  with one UEB entry per catchment). Includes Python tests and an opt-in integration test; see
  `ngen_data_prep/README.md`.
- VS Code Dev Container (`.devcontainer/`) and `.vscode/tasks.json`/`launch.json` for building and
  debugging this project without a native toolchain install; see `ueb-bmi-vscode-setup.md`.
- Support for ngen to set the model's start/end time and timestep directly at initialization,
  overriding the values in the control file.
- Duplicate-warning suppression (#18).
- `Tmin` and `Tmax` (daily minimum/maximum air temperature, `degC`) are now BMI input variables;
  `GetInputItemCount()` returns 10 instead of 8. Realizations that don't supply or map these two
  variables may fail in ngen, which requests a provider for every input variable.
- `examples/TWDEF_original/` single-cell example, with its committed reference output
  (`Point00.txt`, `SWE.nc`, `SWISM.nc`, `SWIT.nc`), and a matching `run_bmiuebcxx` debug launch
  configuration in `.vscode/launch.json`.

### Changed
- Output variables returned through `GetValuePtr` are now the mean over all active cells of a
  catchment instead of the first cell's value.

- `README.md` rewritten with real project description, dependency, build, and usage documentation
  (previously the unfilled open-source project template).
- EWTS-dependent code is now excluded at compile time via the `UEB_USE_EWTS` preprocessor symbol
  when `USE_EWTS` is off, instead of relying on a generic definition from the ewts library.
- `USE_EWTS` CMake option defaults to `ON`.
- Some internal method renames.
- The diurnal temperature range (`Trange`) is now computed directly as `Tmax - Tmin` from the
  supplied forcings, replacing the previous default of 8 C and the scan of `Ta` values within the
  same day. If the supplied range is not positive, a warning is logged and `Trange` falls back to
  8 C.
- `GetCurrentTime()` rounds the elapsed model time to the nearest whole second, so floating-point
  error in the Julian-date arithmetic (e.g. 3599.99998 s) no longer puts UEB's time out of step
  with ngen's.
- In `snowdgtv.cpp`, the canopy variables `Tc`, `Qmc` and `smeltC` are now initialized to NaN
  instead of -999.

### Fixed

- `cmake --install` now installs all UEB headers (and `bmi.hxx`) to `include/`; before, the
  repeated `PUBLIC_HEADER` property kept only `Logger.hpp`.
- README: EWTS is off by default (`USE_EWTS=OFF`), not on.
- An initialization error and a related model-timing issue introduced while adding ngen-supplied
  time info.
- When `irad` is 1, incoming shortwave radiation (`Qsi`) is now read through the forcing accessor.
  The old direct per-timestep array read returned the wrong value when `Qsi` was a constant
  (infType 2) or supplied by ngen (infType 3), because those values are kept in a fixed slot.
- Canopy melt (`smeltC`) is set to 0 when there is no canopy (`LAI == 0` or `Cc == 0`).

## [3.1.2.2.0] - 2026-05-26

### Added

- Integrated the `nwm-ewts` logging library.
- New output variables.
- Compile-time output suppression option (NGWPC-9628) (#10).
- Duplicate-warning suppression (#19).

### Changed

- Reordered output variables and updated unit conversions.
- `LOG` is now defined in this submodule instead of relying on a generic definition from the ewts
  library.

### Fixed

- Throttled repetitive UEB warnings (#23).
- Minor spacing and typo fixes.

## [3.1.2.1.0] - 2026-02-11

### Added

- New `Zw` parameter for the nominal wind-speed measurement height, separated from `z` (the
  measurement height for air temperature and humidity).
- `GetLogLevel` exposed from the BMI source.

### Changed

- Time-step calculation is now inclusive of the model end time.

## [3.1.2.0.0] - 2025-10-14

### Changed

- Adapted state serialization to a revised protocol.
- Updated the `examples/TWDEF_onecell` inputs so the standalone test reproduces the same results as
  the original (pre-BMI) UEB code for a single cell; added a benchmark output file
  (`Point00.txt.bench_mark`) and the original code's output (`Point00.txt.original_parallel_out`)
  for verification.

### Removed

- The original multi-cell `TWDEF/` example dataset from the legacy UEB code — incompatible with
  this BMI version, which only processes a single cell.

### Fixed

- Restored standalone-driver lines in `bmi_main.cxx` that had been mistakenly left commented out.
- Downgraded some harmless log messages from `SEVERE` to `INFO`.

## [3.1.1.5.0-rc1] - 2025-09-09

### Added

- Boost-serialization-based model state save/restore for BMI (hot-start support).

### Changed

- `Logger` made a static class, so instantiating a logger object is no longer necessary.
- Standardized on the `LOG` macro across all C++ modules.
- Adjusted log levels (`ERROR` → `WARNING`, `WARN` → `SEVERE`) and added a logging-enabled check
  before logging.

## [3.1.1.4.0-rc1] - 2025-06-11

### Changed

- The UEB log path environment variable is now read once instead of on every catchment
  initialization.
- Updated default log directory behavior for when ngen's log file environment variable isn't set.
- Cleaned up source/header file indentation.

### Removed

- `version.txt` (superseded by build-time version reporting).

## [1.3.0] - 2025-03-19

### Changed

- Default log level set to `INFO`.
- String streams are now cleared before reuse; method argument defaults moved to header
  declarations.

## [1.2.0] - 2025-02-26

### Added

- RTX licensing verbiage.

## [1.1.0] - 2025-02-01

### Added

- Dynamic log-level configuration for UEB-BMI modules.
- A version file recording the repository version and release commit hash.

### Changed

- Simplified the CMake build process.

### Fixed

- Added missing error/warning messages (NGWPC-4427).

## [1.0.0] - 2024-10-31

### Added

- First stable release: `BmiUEB` implementing the BMI `Initialize`/`Update`/`UpdateUntil`/`Finalize`
  lifecycle, built as a shared library (`bmiuebcxx`) plus a standalone test driver
  (`run_bmiuebcxx`).
- ngen AORC forcing integration — all 8 AORC variables can be passed in via BMI `SetValue` instead
  of read from disk, including a specific-humidity-to-relative-humidity conversion and a default
  8-degree daily temperature range fallback when daily min/max aren't available.
- Aggregated and 3D NetCDF outputs, with UDUNITS2-conformant unit strings.
- Configurable logging, including reading the log file path from an environment variable.
- A single-catchment (`TWDEF_onecell`) test case.

### Fixed

- Crashes when combining UEB with topmodel, via copy-and-swap assignment operators on
  `ForcingVariables`, `OutControl`, `SiteVariables`, and `Watershed`.
- Thread-safety of `ForcingVariables`' assignment operator (ngen is multi-threaded).
- `GetValuePtr` only worked correctly for a single grid cell.
- A libcurl static-linking failure on Rocky Linux 8 (switched to the shared library).
- Forcing-variable memory allocation.
