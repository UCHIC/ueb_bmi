FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

# --- Base toolchain + ueb_bmi's build/runtime dependencies -------------------
# libboost-dev on 24.04 (noble) is Boost 1.83, satisfying the
# `find_package(Boost 1.79.0 REQUIRED COMPONENTS serialization)` in
# CMakeLists.txt - Ubuntu 22.04 only ships 1.74, which is too old.
#
# ueb_bmi's own netCDF I/O (src/ueb/ncfunctions.cpp) only calls the parallel
# nc_*_par functions inside `#ifdef MPI_PARALLEL` blocks, and MPI_PARALLEL is
# never defined by CMakeLists.txt/src/CMakeLists.txt, so the plain (non-MPI)
# apt netCDF-C package is sufficient here - no MPI toolchain or from-source
# parallel netCDF/HDF5 build needed for this repo.
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        gdb \
        make \
        cmake \
        git \
        wget \
        curl \
        ca-certificates \
        pkg-config \
        libnetcdf-dev \
        libboost-dev \
        libboost-serialization-dev \
        python3 \
        python3-pip \
        sudo \
    && rm -rf /var/lib/apt/lists/*

# For poking at UEB's NetCDF output/input files from a Python shell.
RUN pip3 install --no-cache-dir --break-system-packages netCDF4

# --- bmi-cxx header ----------------------------------------------------------
# CMakeLists.txt requires a `bmi-cxx` checkout and fails to configure without
# one; it normally lives at `<ngen>/extern/bmi-cxx`, a sibling directory
# inside a full ngen source tree (see ngen's .gitmodules, which pulls it from
# https://github.com/csdms/bmi-cxx.git). It's a single header, bmi.hxx,
# declaring the abstract bmi::Bmi interface that BmiUEB implements. Since this
# repo is built standalone here (no surrounding ngen tree), vendor that header
# into a fixed path instead and point CMake at it explicitly when configuring:
#   cmake -DBMICXX_INCLUDE_DIRS=$BMICXX_INCLUDE_DIRS ...
ENV BMICXX_INCLUDE_DIRS=/opt/bmi-cxx
RUN git clone --depth 1 https://github.com/csdms/bmi-cxx.git "$BMICXX_INCLUDE_DIRS"

# EWTS (NWM's logging library, see src/utilities/Logger.hpp) is an internal
# NWM package with no public source, so it isn't installed here. Configure
# with -DUSE_EWTS=OFF to build against Logger.hpp's stdout fallback logger
# instead - this is a supported, unmodified code path in the repo already.

# --- Non-root user (keeps bind-mounted repo files owned by you, not root) ----
ARG USERNAME=vscode
ARG USER_UID=1000
ARG USER_GID=$USER_UID

# ubuntu:24.04 already ships a default "ubuntu" user/group at uid/gid 1000;
# drop it first so it doesn't collide with vscode at the same id.
RUN if getent passwd $USER_UID > /dev/null; then userdel -r "$(getent passwd $USER_UID | cut -d: -f1)"; fi \
    && if getent group $USER_GID > /dev/null; then groupdel "$(getent group $USER_GID | cut -d: -f1)"; fi \
    && groupadd --gid $USER_GID $USERNAME \
    && useradd --uid $USER_UID --gid $USER_GID -m -s /bin/bash $USERNAME \
    && echo "$USERNAME ALL=(root) NOPASSWD:ALL" > /etc/sudoers.d/$USERNAME \
    && chmod 0440 /etc/sudoers.d/$USERNAME

USER $USERNAME
