#!/usr/bin/env bash
# Build UEB (libbmiuebcxx.so) for an existing ngen, without root, into a user prefix.
#
# UEB is an ngen add-on: ngen loads the library at run time (dlopen) from the path in the
# realization's "library_file", so it can be built next to any ngen binary, for example one that
# an administrator installed on a JupyterHub server. This script builds, into PREFIX:
#
#   PREFIX/ewts/                EWTS (logging library UEB is linked against) + its ngen bridge
#   PREFIX/lib/libbmiuebcxx.so  UEB, with an RPATH to Boost, EWTS and MPI (no LD_LIBRARY_PATH)
#   PREFIX/include/             UEB headers and bmi.hxx (for pymt_ueb and other C++ callers)
#   PREFIX/boost/               Boost 1.79.0 with serialization, only with --with-boost
#
# Settings come from the environment, from NAME=value arguments, or from the options below.
#
#   PREFIX               install prefix                       (default: $HOME/.local/ueb)
#   BOOST_ROOT           Boost >= 1.79.0 with the compiled serialization library
#   NETCDF_C_LIB_DIR     NetCDF-C library dir                 (default: nc-config --libdir)
#   NETCDF_C_INCLUDE_DIR NetCDF-C include dir                 (default: nc-config --includedir)
#   EWTS_SRC             EWTS source checkout                 (default: clone EWTS_REPO at EWTS_REF)
#   EWTS_DIR             existing EWTS install (folder with ewtsConfig.cmake); skips the EWTS build
#   BMICXX_INCLUDE_DIRS  folder with bmi.hxx                  (default: download bmi-cxx BMICXX_REF)
#   BUILD_DIR            scratch build folder                 (default: PREFIX/build)
#   JOBS                 parallel build jobs                  (default: nproc)
#
# Example (JupyterHub, no root):
#   git clone -b ueb-bmi-data-prep https://github.com/UCHIC/ueb_bmi.git
#   ueb_bmi/scripts/build_for_ngen.sh BOOST_ROOT=/opt/boost
#   # or, with no usable Boost on the server:
#   ueb_bmi/scripts/build_for_ngen.sh --with-boost
#
# Requires: a C++17 compiler, CMake >= 3.20, make, git, curl, NetCDF-C (library and headers),
# MPI (mpicxx and headers; the EWTS ngen bridge links it) and gfortran (EWTS's top-level CMake
# project enables Fortran even though only its C++ parts are built), a C compiler and Python 3
# (EWTS's CMake requires both to configure).
#
# The build folder (BUILD_DIR, with the EWTS clone and Boost sources) can be deleted afterwards.
set -euo pipefail

EWTS_REPO=${EWTS_REPO:-https://github.com/NGWPC/nwm-ewts-archive.git}
EWTS_REF=${EWTS_REF:-f7c84cb50102de53eddf05628bca85d4d651c87c}  # ngen's extern/ewts pin
# ngen's extern/bmi-cxx pin: v2.0.2 plus a virtual destructor, which adds vtable slots, so a UEB
# built against plain v2.0.2 gets ngen's BMI calls in the wrong methods.
BMICXX_REF=${BMICXX_REF:-7c9a1d07bfb566027df337bbf83051da7fac4004}
BOOST_VERSION=${BOOST_VERSION:-1.79.0}

UEB_SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
WITH_BOOST=0

usage() {
    sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//'
    cat <<'EOF'
Options:
  --prefix DIR       same as PREFIX=DIR
  --boost-root DIR   same as BOOST_ROOT=DIR
  --with-boost       build Boost (serialization only) into PREFIX/boost and use it
  --ewts-src DIR     same as EWTS_SRC=DIR
  --ewts-dir DIR     same as EWTS_DIR=DIR
  --jobs N           same as JOBS=N
  -h, --help         show this help
EOF
}

die() { echo "ERROR: $*" >&2; exit 1; }
step() { echo; echo "=== $* ==="; }

while [ $# -gt 0 ]; do
    case "$1" in
        --prefix) PREFIX=${2:?--prefix needs a value}; shift ;;
        --boost-root) BOOST_ROOT=${2:?--boost-root needs a value}; shift ;;
        --with-boost) WITH_BOOST=1 ;;
        --ewts-src) EWTS_SRC=${2:?--ewts-src needs a value}; shift ;;
        --ewts-dir) EWTS_DIR=${2:?--ewts-dir needs a value}; shift ;;
        --jobs) JOBS=${2:?--jobs needs a value}; shift ;;
        -h|--help) usage; exit 0 ;;
        [A-Z]*=*)
            [[ ${1%%=*} =~ ^[A-Z_][A-Z0-9_]*$ ]] || die "not a setting: $1"
            export "${1?}" ;;
        *) usage >&2; die "unknown argument: $1" ;;
    esac
    shift
done

PREFIX=${PREFIX:-$HOME/.local/ueb}
mkdir -p "$PREFIX"
PREFIX=$(cd "$PREFIX" && pwd)
BUILD_DIR=${BUILD_DIR:-$PREFIX/build}
JOBS=${JOBS:-$(nproc 2>/dev/null || echo 4)}

# ---------------------------------------------------------------- prerequisites
step "Checking prerequisites"
missing=()
for tool in cmake make git cc c++ mpicxx gfortran python3; do
    command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
done
[ -n "${BMICXX_INCLUDE_DIRS:-}" ] || command -v curl >/dev/null 2>&1 || missing+=(curl)
if [ -z "${NETCDF_C_LIB_DIR:-}" ] || [ -z "${NETCDF_C_INCLUDE_DIR:-}" ]; then
    if command -v nc-config >/dev/null 2>&1; then
        NETCDF_C_LIB_DIR=${NETCDF_C_LIB_DIR:-$(nc-config --libdir)}
        NETCDF_C_INCLUDE_DIR=${NETCDF_C_INCLUDE_DIR:-$(nc-config --includedir)}
    else
        missing+=("nc-config (or set NETCDF_C_LIB_DIR and NETCDF_C_INCLUDE_DIR)")
    fi
fi
if [ ${#missing[@]} -gt 0 ]; then
    die "missing: ${missing[*]}. These need a system install (ask your administrator); mpicxx comes
       with the MPI development package (e.g. libopenmpi-dev) and gfortran with gcc-gfortran."
fi
[ -r "$NETCDF_C_INCLUDE_DIR/netcdf.h" ] || die "no netcdf.h in $NETCDF_C_INCLUDE_DIR (set NETCDF_C_INCLUDE_DIR)"
echo "cmake:   $(cmake --version | head -1)"
echo "MPI:     $(mpicxx --version 2>/dev/null | head -1) ($(command -v mpicxx))"
echo "NetCDF:  $NETCDF_C_LIB_DIR"

# MPI library folders, for the RPATH (Open MPI and MPICH spell this differently).
MPI_LIBDIRS=$(mpicxx --showme:libdirs 2>/dev/null \
    || mpicxx -show 2>/dev/null | tr ' ' '\n' | sed -n 's/^-L//p' | tr '\n' ' ' || true)

# ---------------------------------------------------------------- Boost
if [ "$WITH_BOOST" = 1 ]; then
    if [ -n "${BOOST_ROOT:-}" ] && [ "$BOOST_ROOT" != "$PREFIX/boost" ]; then
        echo "WARNING: --with-boost given; ignoring BOOST_ROOT=$BOOST_ROOT" >&2
    fi
    BOOST_ROOT=$PREFIX/boost
    if [ -r "$BOOST_ROOT/include/boost/version.hpp" ] && ls "$BOOST_ROOT"/lib/libboost_serialization.* >/dev/null 2>&1; then
        step "Boost already in $BOOST_ROOT"
    else
        step "Building Boost $BOOST_VERSION (serialization) into $BOOST_ROOT"
        command -v curl >/dev/null 2>&1 || die "curl is needed to download Boost"
        archive="boost_${BOOST_VERSION//./_}"
        mkdir -p "$BUILD_DIR"
        if [ ! -x "$BUILD_DIR/$archive/bootstrap.sh" ]; then
            rm -rf "${BUILD_DIR:?}/$archive"
            curl -fL -o "$BUILD_DIR/$archive.tar.bz2" \
                "https://archives.boost.io/release/$BOOST_VERSION/source/$archive.tar.bz2"
            tar -xjf "$BUILD_DIR/$archive.tar.bz2" -C "$BUILD_DIR"
            rm "$BUILD_DIR/$archive.tar.bz2"
        fi
        (cd "$BUILD_DIR/$archive" \
            && ./bootstrap.sh --with-libraries=serialization --prefix="$BOOST_ROOT" \
            && ./b2 -j"$JOBS" link=shared threading=multi variant=release install)
        [ -r "$BOOST_ROOT/include/boost/version.hpp" ] || die "Boost install did not complete"
    fi
fi
[ -n "${BOOST_ROOT:-}" ] || die "set BOOST_ROOT to a Boost >= 1.79.0 with the serialization library, or pass --with-boost"
BOOST_ROOT=$(cd "$BOOST_ROOT" && pwd)
if [ -d "$BOOST_ROOT/include/boost" ]; then
    BOOST_INCLUDE=$BOOST_ROOT/include
elif [ -d "$BOOST_ROOT/boost" ]; then
    BOOST_INCLUDE=$BOOST_ROOT  # an unpacked source tree: headers only
else
    die "no boost/ headers under $BOOST_ROOT"
fi
BOOST_LIBDIR=
for d in "$BOOST_ROOT/lib" "$BOOST_ROOT/lib64" "$BOOST_ROOT/stage/lib"; do
    if ls "$d"/libboost_serialization.so* >/dev/null 2>&1; then BOOST_LIBDIR=$d; break; fi
done
[ -n "$BOOST_LIBDIR" ] || die "no libboost_serialization.so under $BOOST_ROOT (UEB needs the compiled
       library, not just headers). Point BOOST_ROOT at a built Boost or pass --with-boost."
echo "Boost:   $BOOST_ROOT (library in $BOOST_LIBDIR)"

# ---------------------------------------------------------------- bmi.hxx
if [ -z "${BMICXX_INCLUDE_DIRS:-}" ]; then
    BMICXX_INCLUDE_DIRS=$BUILD_DIR/bmi-cxx-$BMICXX_REF
    if [ ! -r "$BMICXX_INCLUDE_DIRS/bmi.hxx" ]; then
        step "Downloading bmi.hxx (bmi-cxx $BMICXX_REF)"
        mkdir -p "$BMICXX_INCLUDE_DIRS"
        curl -fL -o "$BMICXX_INCLUDE_DIRS/bmi.hxx" \
            "https://raw.githubusercontent.com/csdms/bmi-cxx/$BMICXX_REF/bmi.hxx"
    fi
fi
[ -r "$BMICXX_INCLUDE_DIRS/bmi.hxx" ] || die "no bmi.hxx in $BMICXX_INCLUDE_DIRS"

# CMake 4 refuses projects declaring cmake_minimum_required < 3.5 (UEB says 3.0).
COMPAT=()
cmake_major=$(cmake --version | sed -n 's/^cmake version \([0-9]*\).*/\1/p')
if [ "${cmake_major:-0}" -ge 4 ]; then COMPAT=(-DCMAKE_POLICY_VERSION_MINIMUM=3.5); fi

# ---------------------------------------------------------------- EWTS
if [ -n "${EWTS_DIR:-}" ]; then
    [ -r "$EWTS_DIR/ewtsConfig.cmake" ] || die "no ewtsConfig.cmake in EWTS_DIR=$EWTS_DIR"
    EWTS_LIBDIR=$(cd "$EWTS_DIR/../.." && pwd)    # <prefix>/lib[64]/cmake/ewts -> <prefix>/lib[64]
    EWTS_PREFIX=$(cd "$EWTS_LIBDIR/.." && pwd)
    step "Using EWTS from $EWTS_PREFIX"
else
    EWTS_PREFIX=$PREFIX/ewts
    if [ -z "${EWTS_SRC:-}" ]; then
        EWTS_SRC=$BUILD_DIR/ewts-src
        if [ ! -d "$EWTS_SRC/.git" ]; then
            step "Cloning EWTS ($EWTS_REF)"
            git clone --quiet "$EWTS_REPO" "$EWTS_SRC"
        fi
        git -C "$EWTS_SRC" checkout --quiet "$EWTS_REF"
    fi
    EWTS_SRC=$(cd "$EWTS_SRC" && pwd)
    step "Building EWTS from $EWTS_SRC into $EWTS_PREFIX"
    # Configure from the EWTS root (it has the project() call). Only the C++ runtime and the ngen
    # bridge are built: the default target set also builds a Python wheel with pip, which needs
    # network access and writes into the source tree. The bridge includes Boost property_tree
    # headers without find_package(Boost), so Boost goes in through CMAKE_CXX_FLAGS.
    rm -f "$BUILD_DIR/ewts/CMakeCache.txt"   # settings may have changed since a previous run
    cmake -S "$EWTS_SRC" -B "$BUILD_DIR/ewts" ${COMPAT[@]+"${COMPAT[@]}"} \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX="$EWTS_PREFIX" \
        -DCMAKE_INSTALL_LIBDIR=lib \
        -DCMAKE_CXX_FLAGS="-I$BOOST_INCLUDE" \
        -DEWTS_BUILD_C=OFF -DEWTS_BUILD_FORTRAN=OFF -DEWTS_BUILD_CPP=ON -DEWTS_WITH_NGEN=ON \
        -DCMAKE_INSTALL_RPATH="$EWTS_PREFIX/lib" \
        -DCMAKE_INSTALL_RPATH_USE_LINK_PATH=ON
    cmake --build "$BUILD_DIR/ewts" --target ewts_cpp ewts_ngen_bridge -j "$JOBS"
    echo "(A 'No EWTS wheel found' warning below is expected: the Python wheel is not built.)"
    cmake --install "$BUILD_DIR/ewts"
    EWTS_DIR=$EWTS_PREFIX/lib/cmake/ewts
    EWTS_LIBDIR=$EWTS_PREFIX/lib
fi

# ---------------------------------------------------------------- UEB
step "Building UEB from $UEB_SRC into $PREFIX"
rpath="$BOOST_LIBDIR;$EWTS_LIBDIR;$NETCDF_C_LIB_DIR"
for d in $MPI_LIBDIRS; do rpath="$rpath;$d"; done
rm -f "$BUILD_DIR/ueb/CMakeCache.txt"   # FindBoost/ewts results are cached; BOOST_ROOT may have changed
cmake -S "$UEB_SRC" -B "$BUILD_DIR/ueb" ${COMPAT[@]+"${COMPAT[@]}"} \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$PREFIX" \
    -DCMAKE_INSTALL_LIBDIR=lib \
    -DBOOST_ROOT="$BOOST_ROOT" -DBoost_NO_SYSTEM_PATHS=ON \
    -DCMAKE_CXX_FLAGS="-I$BOOST_INCLUDE" \
    -DBMICXX_INCLUDE_DIRS="$BMICXX_INCLUDE_DIRS" \
    -DNETCDF_C_LIB_DIR="$NETCDF_C_LIB_DIR" -DNETCDF_C_INCLUDE_DIR="$NETCDF_C_INCLUDE_DIR" \
    -DUSE_EWTS=ON -Dewts_DIR="$EWTS_DIR" \
    -DCMAKE_POLICY_DEFAULT_CMP0057=NEW \
    -DCMAKE_INSTALL_RPATH="$rpath" \
    -DCMAKE_INSTALL_RPATH_USE_LINK_PATH=ON
cmake --build "$BUILD_DIR/ueb" -j "$JOBS"
cmake --install "$BUILD_DIR/ueb"

# ---------------------------------------------------------------- check
LIB=$PREFIX/lib/libbmiuebcxx.so
[ -f "$LIB" ] || die "$LIB was not installed"
step "Checking that $LIB loads without LD_LIBRARY_PATH"
if command -v ldd >/dev/null 2>&1; then
    unresolved=$(env -u LD_LIBRARY_PATH ldd "$LIB" | grep "not found" || true)
    if [ -n "$unresolved" ]; then
        echo "$unresolved" >&2
        die "some libraries of $LIB are not found; ngen will fail to load it"
    fi
    env -u LD_LIBRARY_PATH ldd "$LIB" | grep -E "boost|ewts|mpi|netcdf" | sed 's/^/  /' || true
fi

cat <<EOF

UEB is installed.
  library (realization "library_file", ueb_ngen_prep.py --ueb-lib):
    $LIB
  headers: $PREFIX/include
  EWTS:    $EWTS_PREFIX

UEB logs through EWTS (see the README for where log files go). If your ngen was built with MPI,
it should use the same MPI as this build (shown above); a non-MPI ngen is fine.
EOF
