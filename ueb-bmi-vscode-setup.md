# ueb_bmi VSCode Development Environment Setup Guide

## Project Overview

**ueb_bmi** is a C++17 [BMI](https://bmi.readthedocs.io/) (Basic Model Interface) wrapper around
UEB (Utah Energy Balance snow model), built to run inside NOAA-OWP's
[ngen](https://github.com/NOAA-OWP/ngen) NextGen modeling framework as a `bmi_c++` module. It's a
CMake project with two build targets:

- **`bmiuebcxx`** — shared library (`libbmiuebcxx.so`), the actual BMI module ngen loads
- **`run_bmiuebcxx`** — standalone executable built from the same sources, for running/debugging
  UEB outside of ngen (takes one arg, a UEB control file, e.g. `run_bmiuebcxx control.dat`)

Dependencies: Boost ≥1.79 (serialization component), netCDF-C, and a vendored `bmi-cxx` header
(the abstract `bmi::Bmi` interface, normally a sibling directory inside a full ngen checkout — see
[Dependencies vendored in the container](#dependencies-vendored-in-the-container) below).

> This project has no native (non-Docker) setup documented — the Dev Container is the only
> supported way to build and debug it. Everything below assumes you're using it.

## Table of Contents
1. [Dev Container Setup (Docker)](#dev-container-setup-docker)
2. [VSCode Setup](#vscode-setup)
3. [Building the Project](#building-the-project)
4. [Debugging](#debugging)
5. [Running with Test Data](#running-with-test-data)
6. [Troubleshooting](#troubleshooting)
7. [Project Structure](#project-structure)
8. [Additional Resources](#additional-resources)
9. [Quick Start Checklist](#quick-start-checklist)

---

## Dev Container Setup (Docker)

### Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) installed and running
- VS Code extension: **Dev Containers** (`ms-vscode-remote.remote-containers`)

### Steps

1. Open this project folder in VS Code
2. Command Palette (`Cmd/Ctrl+Shift+P`) → **"Dev Containers: Reopen in Container"** (or click the
   notification VS Code shows automatically when it detects `.devcontainer/`)
3. First time only: VS Code builds the image — this takes a minute or two; subsequent reopens
   reuse the cached image and are near-instant
4. Once the container is up, build and debug as described in
   [Building the Project](#building-the-project) and [Debugging](#debugging) below

### What the image gives you

- **Ubuntu 24.04** — chosen specifically because its apt `libboost-dev` package is Boost 1.83,
  satisfying this project's `find_package(Boost 1.79.0 REQUIRED COMPONENTS serialization)`.
- **Plain (non-parallel) `libnetcdf-dev`** — `src/ueb/ncfunctions.cpp` has an MPI-parallel NetCDF
  code path (`nc_open_par`, `MPI::Intracomm`, etc.), but it's entirely gated behind an
  `MPI_PARALLEL` preprocessor macro that this project's `CMakeLists.txt` never defines.
  So the standard apt netCDF-C package is sufficient.
- `gdb`, with `--cap-add=SYS_PTRACE`/`seccomp=unconfined` set on the container so breakpoints and
  stepping work reliably (Docker's default seccomp profile blocks the ptrace calls gdb needs).
- The C/C++ and CMake Tools VS Code extensions, and IntelliSense settings, pre-configured via
  `.devcontainer/devcontainer.json`.

### Dependencies vendored in the container

- **`bmi-cxx` header** (`/opt/bmi-cxx`, set as `$BMICXX_INCLUDE_DIRS`) — `CMakeLists.txt` hard
  requires a `bmi-cxx` checkout and fails to configure without one. It normally lives at
  `<ngen>/extern/bmi-cxx`, a sibling directory inside a full ngen source tree (see ngen's
  `.gitmodules`, which pulls it from `https://github.com/csdms/bmi-cxx.git`). Since this repo is
  built standalone here (no surrounding ngen tree), the Dockerfile clones that same public repo to
  a fixed path instead.

### What it doesn't cover

- **EWTS logging** — `src/utilities/Logger.hpp` can log through EWTS (an internal NWM logging
  library with no public source) or fall back to a stdout logger, controlled by the `USE_EWTS`
  CMake option. EWTS isn't installed in this container, so all configure commands here use
  `-DUSE_EWTS=OFF` — a fully supported, unmodified code path, not a workaround.
- **Running inside an actual ngen process** — this setup builds and debugs the standalone
  `run_bmiuebcxx` executable. It does not vendor ngen itself, so you can't exercise `bmiuebcxx.so`
  as a loaded BMI module in a real multi-realization run from inside this container (see
  `examples/bmi_test/` for what that config looks like, for reference only).

---

## VSCode Setup

Nothing to install by hand — `.devcontainer/devcontainer.json` already declares the VS Code
extensions and settings for this workspace, and they're applied automatically the first time you
reopen the folder in the container:

- **C/C++** (`ms-vscode.cpptools`) and **C/C++ Extension Pack** (`ms-vscode.cpptools-extension-pack`)
- **CMake Tools** (`ms-vscode.cmake-tools`)
- **Better C++ Syntax** (`jeff-hykin.better-cpp-syntax`)

IntelliSense is pre-pointed at `/opt/bmi-cxx` and `${workspaceFolder}/src/**`, with C++17/C11
standards matching `CMakeLists.txt`.

Optional extensions some contributors like (not part of the devcontainer, install by hand if you
want them): **GitLens** (`eamodio.gitlens`), **Error Lens** (`usernamehw.errorlens`), **Code Spell
Checker** (`streetsidesoftware.code-spell-checker`).

`.vscode/tasks.json` and `.vscode/launch.json` are also already checked into the repo — no manual
creation step needed, unlike a from-scratch setup.

---

## Building the Project

### Method 1: Using VSCode Tasks (Recommended)

Press `Cmd+Shift+B` (Mac) or `Ctrl+Shift+B` (Linux/Windows) to run the default build task
(**Build ueb_bmi (CMake)**), or open the Command Palette → **Tasks: Run Task** to pick a specific
one:

- **CMake: Configure (Debug)** — runs `cmake -B cmake_build -S . -DCMAKE_BUILD_TYPE=Debug -DBMICXX_INCLUDE_DIRS=$BMICXX_INCLUDE_DIRS -DUSE_EWTS=OFF`
- **Build ueb_bmi (CMake)** — the default build task; re-runs Configure first (cheap/idempotent),
  then `cmake --build cmake_build -j4`
- **Clean ueb_bmi** — `rm -rf cmake_build`
- **Rebuild ueb_bmi** — Clean, then Build (a full fresh build in one step)

### Method 2: Using the Terminal

```bash
# Configure once
cmake -B cmake_build -S . \
    -DCMAKE_BUILD_TYPE=Debug \
    -DBMICXX_INCLUDE_DIRS=$BMICXX_INCLUDE_DIRS \
    -DUSE_EWTS=OFF

# Build
cmake --build cmake_build -j4
```

CMake's default generator on Linux is Unix Makefiles, so once `cmake_build/` is configured you can
equivalently run `make -C cmake_build -j4` (or `cd cmake_build && make -j4`) instead of
`cmake --build cmake_build -j4` — they invoke the same underlying build. There's no handwritten
`Makefile` at the repo root, though — `make` alone from the top level won't find anything to build
until `cmake_build/` has been configured at least once.

### Build Outputs

- `cmake_build/src/libbmiuebcxx.so` — the BMI shared library
- `cmake_build/src/run_bmiuebcxx` — the standalone executable

---

## Debugging

Three configurations are defined in `.vscode/launch.json`:

### "Debug run_bmiuebcxx (TWDEF_onecell)"

The main config. Press `F5`, select it from the Run and Debug panel dropdown if it isn't already
selected. It:
1. Runs the **Build ueb_bmi (CMake)** task first (configures + builds if needed)
2. Launches `cmake_build/src/run_bmiuebcxx control.dat` under `gdb`, with the working directory set
   to `examples/TWDEF_onecell` (required — `control.dat` and the files it references resolve
   relative to cwd)

### "Debug run_bmiuebcxx (TWDEF_original)"

The same as above, but with the working directory set to `examples/TWDEF_original`. Running it
overwrites that folder's committed reference output (see
[Running with Test Data](#running-with-test-data)).

### "Attach to running UEB process"

Attaches gdb to an already-running `run_bmiuebcxx` process (Command Palette → pick the PID). Useful
if you started the executable manually from a terminal first.

### Setting Breakpoints

- Click in the left margin next to a line number in the gutter, or press `F9` on a line
- A good first breakpoint to try: `src/bmi/bmi_ueb.cxx`, inside
  `ueb::BmiUEB::Initialize(std::string config_file)` — hitting `F5` should stop there with
  `config_file` visible in the Variables panel and a call stack showing `main` in `bmi_main.cxx`

### Debug Console Commands

```
p myVariable          # print a variable
p myArray[0]@10       # print array elements
p myStruct.member      # print struct members
```

---

## Running with Test Data

`examples/TWDEF_onecell/` is a standalone single-cell UEB test case (`control.dat`, `param.dat`,
`siteinitial.dat`, forcing `.dat` files, `watershed_onecell.nc`, plus a benchmark output file) for
driving `run_bmiuebcxx` directly, without ngen — this is what the debug launch config above uses.

```bash
cd examples/TWDEF_onecell
../../cmake_build/src/run_bmiuebcxx control.dat
cd ../..
```

A successful run logs model start/end datetimes, advances through the full time range, and ends
with `Output and clean up`, having written `Point00.txt`, `SWE.nc`, `SWIT.nc`, and `SWISM.nc` into
`examples/TWDEF_onecell/`. These outputs are gitignored for `TWDEF_onecell`, so runs there leave
`git status` clean. Compare `Point00.txt` against `Point00.txt.bench_mark` to check results.

`examples/TWDEF_original/` uses the same inputs as `TWDEF_onecell` (they are byte-identical), but it
also **commits** its output files (`Point00.txt`, `SWE.nc`, `SWIT.nc`, `SWISM.nc`) as the reference
output for the current code. Running the model in that folder overwrites those tracked files, and
the numbers can differ slightly between platforms (about 2.5e-4 at most on an ARM build). Run in
`TWDEF_onecell` for routine testing. If you do run in `TWDEF_original`, use
`git restore examples/TWDEF_original` afterwards, unless you mean to update the reference.

`examples/bmi_test/` is a different kind of example: a full ngen multi-realization config
(`example_bmi_multi_realization_config_w_ueb.json`) chaining a sloth passthrough module → UEB → PET
→ CFE. It requires a real `ngen` executable, which this devcontainer does not vendor — it's useful
as a reference for UEB's BMI variable names (`Prec`, `Ta`, `Tmin`, `Tmax`, `qair`, `uebu2d`,
`uebv2d`, `Qli`, `Qsi`, `AP` in, `SWIT` out) and their CSDMS standard-name mappings, not as something
you can run here. Note that the example realization config does not yet map `Tmin`/`Tmax`, which
ngen will need a provider for.

---

## Troubleshooting

#### 1. CMake configure fails: `.../bmi-cxx doesn't exist!`

**Cause**: `BMICXX_INCLUDE_DIRS` wasn't passed, or was passed empty.

**Solution**: Always configure with `-DBMICXX_INCLUDE_DIRS=$BMICXX_INCLUDE_DIRS` (the devcontainer
sets that env var to `/opt/bmi-cxx`) — this is already baked into the **CMake: Configure (Debug)**
task, so this should only come up if you're running `cmake` by hand and forget the flag.

#### 2. CMake configure fails: `Could NOT find Boost` or version too old

**Cause**: You're not inside the devcontainer (e.g. running `cmake` on the host Mac, or in some
other container). Boost ≥1.79 is only guaranteed inside this project's devcontainer image (Ubuntu
24.04's apt Boost is 1.83).

**Solution**: Make sure the VS Code status bar shows you're connected to the Dev Container before
building.

#### 3. CMake configure fails: `find_package(ewts CONFIG REQUIRED)` not found

**Cause**: `USE_EWTS` defaults to `ON` in `CMakeLists.txt`, but EWTS (an internal NWM package) isn't
installed in this container.

**Solution**: Always pass `-DUSE_EWTS=OFF` (already in the **CMake: Configure (Debug)** task) to
build against `Logger.hpp`'s stdout fallback logger instead.

#### 4. Breakpoints aren't hit / gdb can't attach

**Cause**: Docker's default seccomp profile blocks the `ptrace` syscall gdb needs.

**Solution**: This is already handled by `--cap-add=SYS_PTRACE`/`--security-opt seccomp=unconfined`
in `.devcontainer/devcontainer.json`'s `runArgs` — if you hit this, check you're running the
container VS Code built from this repo's `.devcontainer/`, not some other image.

#### 5. IntelliSense not working / red squiggles everywhere

**Solution**:
1. Command Palette → **"C/C++: Reset IntelliSense Database"**
2. Command Palette → **"Developer: Reload Window"**
3. Make sure `cmake_build/` has been configured at least once, so headers pulled in via
   `find_package(Boost)`/`find_package(netCDF)` resolve correctly

#### 6. `run_bmiuebcxx` prints `Usage: run_bmiuebcxx CONTROL_FILE` and exits

**Cause**: It takes exactly one argument. If you're using the debug launch config, this shouldn't
happen — `args` is already set to `["control.dat"]`. If running manually, make sure you pass the
control file path.

---

## Project Structure

```
ueb_bmi/
├── .devcontainer/
│   ├── Dockerfile              # Ubuntu 24.04 image: Boost, netCDF, gdb, vendored bmi-cxx
│   └── devcontainer.json       # VS Code extensions/settings, ptrace/seccomp runArgs
├── .vscode/
│   ├── tasks.json              # Configure / Build / Clean / Rebuild tasks
│   └── launch.json             # Debug launch configs (gdb)
├── src/
│   ├── bmi/                    # BMI shim: BmiUEB and its config/state classes
│   │   ├── bmi_ueb.cxx/.hxx    # ueb::BmiUEB - the bmi::Bmi implementation, ngen's entry point
│   │   ├── bmi_main.cxx        # main() for the standalone run_bmiuebcxx executable
│   │   ├── ControlFile.*       # Parses the master control file (paths, timing)
│   │   ├── Parameters.*        # Per-cell model parameters
│   │   ├── SiteVariables.*     # Site characteristics
│   │   ├── ForcingVariables.*  # Forcing time series (precip, temp, wind, radiation, ...)
│   │   ├── OutControl.*        # Output variable selection/formatting
│   │   └── Watershed.*         # Grid/point geometry from the watershed NetCDF
│   ├── ueb/                    # Core UEB snow energy-balance physics/numerics
│   │   └── snowdgtv.cpp, canopy.cpp, snowxv.cpp, uebinputs.cpp, ncfunctions.cpp, ...
│   ├── utilities/
│   │   └── Logger.hpp          # LOG(...) macro - EWTS or stdout fallback, per UEB_USE_EWTS
│   └── CMakeLists.txt          # Defines bmiuebcxx (shared lib) and run_bmiuebcxx (executable)
├── examples/
│   ├── TWDEF_onecell/          # Standalone single-cell test case for run_bmiuebcxx
│   ├── TWDEF_original/         # Same inputs as TWDEF_onecell, with committed reference output
│   └── bmi_test/               # Full ngen multi-realization config (reference only, needs ngen)
├── build.bash                  # Maintainer's original scratch build script (machine-specific
│                                # paths; documents which CMake variables this project expects)
├── CMakeLists.txt               # Top-level: finds Boost, bmi-cxx, netCDF
├── CLAUDE.md                    # Guidance for Claude Code working in this repo
└── .gitignore
```

---

## Additional Resources

- **BMI specification**: https://bmi.readthedocs.io/
- **bmi-cxx** (vendored header): https://github.com/csdms/bmi-cxx
- **ngen** (the framework this module plugs into): https://github.com/NOAA-OWP/ngen
- **VSCode C++ docs**: https://code.visualstudio.com/docs/languages/cpp
- **VSCode debugging docs**: https://code.visualstudio.com/docs/editor/debugging
- **VSCode tasks docs**: https://code.visualstudio.com/docs/editor/tasks

---

## Quick Start Checklist

- [ ] Install Docker Desktop and the VS Code Dev Containers extension
- [ ] Open this folder in VS Code → **"Dev Containers: Reopen in Container"**
- [ ] Build: `Cmd/Ctrl+Shift+B`, or Command Palette → Tasks: Run Task → **Build ueb_bmi (CMake)**
- [ ] Smoke test: `cd examples/TWDEF_onecell && ../../cmake_build/src/run_bmiuebcxx control.dat`
- [ ] Set a breakpoint in `src/bmi/bmi_ueb.cxx` (`BmiUEB::Initialize`) and press `F5`
- [ ] Select **"Debug run_bmiuebcxx (TWDEF_onecell)"** if not already selected (the
      **TWDEF_original** config also works, but overwrites that folder's committed reference output)

---

## License

See `LICENSE` (BSD-style, Copyright Raytheon Company) and `TERMS.md`.
