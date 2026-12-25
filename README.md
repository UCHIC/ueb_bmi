# ueb_bmi

**Description**: A C++17 [BMI](https://bmi.readthedocs.io/) (Basic Model Interface) wrapper around
UEB (Utah Energy Balance snow accumulation and melt model), built to run inside NOAA-OWP's
[ngen](https://github.com/NOAA-OWP/ngen) NextGen modeling framework as a `bmi_c++` module. It lets
UEB be coupled with other ngen formulations (e.g. CFE, PET, SLoTH) in a multi-module realization.

- **Technology stack**: C++17, built with CMake. Depends on Boost (serialization component) and
  netCDF-C, and links against a vendored `bmi-cxx` header providing the abstract `bmi::Bmi`
  interface it implements.
- **Status**: See [CHANGELOG.md](CHANGELOG.md).

## Dependencies

- A C++17 compiler
- CMake
- Boost >= 1.79 (serialization component)
- netCDF-C
- [`bmi-cxx`](https://github.com/csdms/bmi-cxx) — the abstract `bmi::Bmi` interface header this
  project implements. Normally a sibling directory inside a full ngen checkout (`ngen/extern/bmi-cxx`);
  when building standalone, point CMake at a checkout of it explicitly (see Installation below).
- Optional: EWTS (NWM's Error, Warning and Trapping System logging library,
  [NGWPC/nwm-ewts-archive](https://github.com/NGWPC/nwm-ewts-archive)). It is off by default
  (`USE_EWTS=OFF`), which builds against a stdout fallback logger (see `src/utilities/Logger.hpp`).
  `scripts/build_for_ngen.sh` builds EWTS and turns it on.

## Installation

### Recommended: VS Code Dev Container

The repo includes a `.devcontainer/` that provisions everything needed to build and debug this
project (Ubuntu 24.04 with a new-enough Boost, netCDF-C, gdb, and the vendored `bmi-cxx` header) —
see [ueb-bmi-vscode-setup.md](ueb-bmi-vscode-setup.md) for full setup, build, and debugging
instructions. No native toolchain installation is required.

### Manual build

```bash
cmake -B cmake_build -S . \
    -DCMAKE_BUILD_TYPE=Debug \
    -DBMICXX_INCLUDE_DIRS=/path/to/bmi-cxx \
    -DUSE_EWTS=OFF

cmake --build cmake_build -j4
```

This produces `cmake_build/src/libbmiuebcxx.so` (the BMI shared library ngen loads) and
`cmake_build/src/run_bmiuebcxx` (a standalone executable for running/debugging UEB outside of
ngen). See `build.bash` for further example invocations, including pointing CMake at non-standard
dependency install locations (`LIBCURL_LIB_DIR`, `HDF_LIB_DIR`, `NETCDF_C_LIB_DIR`, etc.).

### Installing UEB for an existing ngen (no root)

UEB is not part of ngen itself: ngen loads `libbmiuebcxx.so` at run time from the path in the
realization's `library_file`. So you can build UEB yourself next to an ngen that someone else
installed, for example on a JupyterHub server where an administrator installed ngen and you only
have your home folder. `scripts/build_for_ngen.sh` does this without root. It builds EWTS and
UEB into a prefix (default `~/.local/ueb`) and gives the library an RPATH, so ngen finds Boost,
EWTS and MPI without `LD_LIBRARY_PATH`.

Prerequisites, normally installed by an administrator (the script names any that are missing):

- C and C++17 compilers, CMake >= 3.20, make, git, curl and Python 3 (EWTS's CMake needs it);
- NetCDF-C library and headers (`nc-config` on `PATH`, or set `NETCDF_C_LIB_DIR` and
  `NETCDF_C_INCLUDE_DIR`);
- MPI with `mpicxx` and headers (the EWTS ngen bridge links MPI);
- gfortran (EWTS's CMake project enables Fortran, even though only its C++ parts are built);
- Boost >= 1.79.0 with the **compiled** `serialization` library. If the server has none, pass
  `--with-boost` to build it into the prefix (a few minutes). This Boost does not have to be the
  one ngen was built with: ngen uses Boost headers only, and UEB finds its own Boost through its
  RPATH.

```bash
git clone -b ngen-plugin https://github.com/UCHIC/ueb_bmi.git
ueb_bmi/scripts/build_for_ngen.sh BOOST_ROOT=/path/to/boost    # or: --with-boost
```

At the end the script prints the library path to pass as `--ueb-lib` to the data preparation
(see [Preparing data for ngen](#preparing-data-for-ngen)), and checks with `ldd` that every
library it needs is found. Run `scripts/build_for_ngen.sh --help` for all settings: another
prefix, an existing EWTS install (`EWTS_DIR`), or local EWTS and `bmi-cxx` checkouts instead of
downloading them (`EWTS_SRC`, `BMICXX_INCLUDE_DIRS`). The build folder (`<prefix>/build`, with
the EWTS clone and any Boost sources) can be deleted afterwards.

The full flow on a JupyterHub server is then:

1. build UEB with the script above;
2. make a Python environment for the data preparation (see [`ngen_data_prep/README.md`](ngen_data_prep/README.md#install));
3. run `ueb_ngen_prep.py` in the ngen run folder with `--ueb-lib ~/.local/ueb/lib/libbmiuebcxx.so`;
4. run the `ngen` command it prints, with the administrator's `ngen`.

Notes:

- **MPI.** UEB is linked to the MPI the script found (it prints which one). If your ngen was built
  with MPI, it should be the same MPI implementation; two different ones in one process can crash.
  A non-MPI ngen is fine.
- **Where UEB's log messages go.** The EWTS ngen bridge is self-contained, so it also works with
  an ngen built without EWTS. If ngen has its own EWTS, UEB still uses the copy built here, as a
  separate logger. It writes log files to `$NGEN_RESULTS_DIR/logs` when
  `NGEN_RESULTS_DIR` is set, and then reads levels from the first `ngen_logging.json` found in that
  folder or a parent folder. Otherwise it writes to `$EWTS_LOG_DIR`, and if that is not set either,
  to `~/run_logs`. `EWTS_LOG_LEVEL` (for example `WARNING`) sets the level.
- **Headers.** The headers, together with `bmi.hxx`, are installed to `<prefix>/include`, so other
  C++ code and the `pymt_ueb` Python wrapper can build against the installed library.

### Installing as an ngen plugin

`ngen-plugin.json` at the root of this repo lets `ngen_bmi` (Python tools for ngen, in
[`tools/ngen-bmi`](https://github.com/pkdash/ngen/tree/ngen-bmi-model-plugins/tools/ngen-bmi) of the
[pkdash/ngen](https://github.com/pkdash/ngen/tree/ngen-bmi-model-plugins) fork, branch
`ngen-bmi-model-plugins`; NOAA-OWP/ngen and CIROH-UA/ngen do not have them yet) build UEB, prepare its inputs, set its parameters and run it, without
model-specific code in ngen. It registers the plugin in your home folder
(`~/.local/share/ngen/plugins/ueb/`), so it works with an ngen an administrator installed. From
Python, for example in a notebook:

```python
from ngen_bmi import Project, plugins

plugins.install("~/ueb_bmi")              # runs scripts/build_for_ngen.sh (needs BOOST_ROOT)
run = plugins.prepare("ueb", gpkg="gage.gpkg", forcing="forcings.nc",
                      start="2010-12-01", end="2011-01-31T23", out="~/runs/gage",
                      extra=["--resolution", "500"])
p = Project.from_run(run)
p.module("ueb").set(rho=300)              # written to copies of each catchment's param.dat
result = p.run("~/runs/gage/rho300")
```

The terminal commands do the same: `ngen-bmi plugin install ~/ueb_bmi`,
`ngen-bmi plugin prepare ueb --gpkg ... --forcing ... --start ... --end ... --out ...` (arguments
after `--` go to `ueb_ngen_prep.py`) and `ngen-bmi plugin run ~/runs/gage`.

- **Prepare** runs `ngen_data_prep/ueb_ngen_prep.py` in the run folder, in its own Python
  environment made once in the plugin folder from `ngen_data_prep/requirements.txt`. The plugin
  always passes `--global` (`ngen_bmi` reads one global realization entry) and writes the
  Tmin/Tmax forcing copy into the run folder, so your forcing file's folder may be read-only.
  `ueb_ngen_prep.py` writes the run file `ngen-run.json`, which names the realization, the
  GeoPackage and the catchments (`--ids`, or all) with their nexuses.
- **Parameters** are the 33 entries of `param.dat`, listed in `ngen_plugin/parameters.json`.
  They are set in the file, not through BMI: `ngen_bmi` writes edited copies of each catchment's
  `param.dat` and points copies of `control.dat` at them. UEB reads `param.dat` by position, so
  the catalog keeps the file's order and a missing key is an error.
- **Python wrapper.** `install` also pip-installs the `pymt_ueb` wrapper (pkdash/BMI), built
  against the installed library; `ngen_bmi` then shows UEB's live values. Without it
  (`plugins.install(..., wrapper=False)`, or `--no-wrapper`), everything above still works, with
  the values read from `param.dat`.
- **Chaining.** The `chain` section says UEB's `SWIT` (rain plus snowmelt) can be a downstream
  model's `atmosphere_water__liquid_equivalent_precipitation_rate`. With
  `ngen-bmi plugin prepare ueb ... --base <realization.json> --feed cfe`, UEB goes just before CFE
  in that realization's `bmi_multi` and CFE takes its precipitation from `SWIT`; t-route then
  routes CFE's runoff if the realization has routing. Options such as `--drop noah` and
  `--fill-zero` are described in "Chaining into a base realization" in the
  [`ngen_bmi` README](https://github.com/pkdash/ngen/blob/ngen-bmi-model-plugins/tools/ngen-bmi/README.md).

## Configuration

UEB itself is configured via a control file (traditionally named `control.dat`) that names the
parameter, site-variable, input-control, output-control, and watershed NetCDF files it reads, plus
the model's start/end date and timestep — see `examples/TWDEF_onecell/control.dat` for a complete
example.

When run as an ngen module, the BMI-facing input/output variable names and their CSDMS standard-name
mappings are configured in ngen's realization JSON — see
`examples/bmi_test/example_bmi_multi_realization_config_w_ueb.json` for a worked multi-module
example (sloth → UEB → PET → CFE).

## Usage

Standalone, outside of ngen:

```bash
cd examples/TWDEF_onecell
../../cmake_build/src/run_bmiuebcxx control.dat
```

This runs UEB through its BMI (`Initialize` → `Update`/`UpdateUntil` → `Finalize`) for a single grid
cell over the full control-file time range, writing `SWE.nc`, `SWIT.nc`, and `SWISM.nc` output.

As an ngen module, `libbmiuebcxx.so` is loaded via a `bmi_c++` formulation entry pointing
`library_file` at it — see `examples/bmi_test/run_test.bash` and its accompanying realization config
for a full example (this requires a separately built `ngen` executable, not included in this repo).

**Known issue (standalone BMI use only):** for forcing UEB reads from its own files (input type 0 or
1 in `inputcontrol.dat`), `GetValuePtr` points at the previous timestep's slot
(`src/bmi/bmi_ueb.cxx`). Calling `set_value` on such a variable before the first `update()` writes
out of bounds and corrupts the heap (`malloc(): invalid next size`); after that the values you set
are ignored. Forcing supplied by ngen (type 3, as written by `ngen_data_prep`) is not affected.

## Preparing data for ngen

To run UEB in ngen you need per-catchment UEB files (`control.dat`, `param.dat`, `siteinitial.dat`,
`inputcontrol.dat`, `outputcontrol.dat` and gridded NetCDFs), a forcing file with daily Tmin/Tmax, and
a realization. The `ngen_data_prep/` tool generates all of them from a hydrofabric GeoPackage and
prints the `ngen` command to run:

```bash
cd <ngen run dir>
python <repo>/ngen_data_prep/ueb_ngen_prep.py --gpkg config/catchments.gpkg \
    --forcing forcings/forcings.nc --grid LAI=lai.tif --grid cc=cc.tif --grid hcan=hcan.tif \
    --dem dem.tif --start 2010-12-01 --end 2011-01-31T23 --ueb-lib <path to libbmiuebcxx.so>
```

Inside an ngen checkout, `<repo>` is `extern/ueb-bmi`. See [`ngen_data_prep/README.md`](ngen_data_prep/README.md)
for installation, the individual scripts, design decisions and known gaps.

## How to test the software

There is no automated test suite for the C++ code. The data-prep tool has its own Python tests
(`python -m pytest ngen_data_prep/tests`, see `ngen_data_prep/README.md`), including an opt-in test
that runs a built `run_bmiuebcxx` on generated files. `examples/TWDEF_onecell/` doubles as an end-to-end
smoke test: build the project, run `run_bmiuebcxx` against it as shown above, and confirm it
completes without error and produces `SWE.nc`/`SWIT.nc`/`SWISM.nc` output.

## Getting help

If you have questions, concerns, or bug reports, please file an issue in this repository's
[issue tracker](https://github.com/NGWPC/ueb_bmi/issues).

## Getting involved

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to contribute.

----

## Open source licensing info

1. [TERMS](TERMS.md)
2. [LICENSE](LICENSE)

----

## Credits and references

1. UEB (Utah Energy Balance) model: [dtarb/UEBFortran](https://github.com/dtarb/UEBFortran) — the
   original Fortran implementation this project's C++ snow-physics code (`src/ueb/`) derives from
2. [csdms/bmi-cxx](https://github.com/csdms/bmi-cxx) — the C++ BMI interface this project implements
3. [NOAA-OWP/ngen](https://github.com/NOAA-OWP/ngen) — the NextGen modeling framework this module
   plugs into
4. [pkdash/ngen](https://github.com/pkdash/ngen/tree/ngen-bmi-model-plugins), branch
   `ngen-bmi-model-plugins` — the ngen fork with `ngen_bmi` and model plugins (`tools/ngen-bmi`),
   used to install, prepare, chain and run UEB as a plugin
