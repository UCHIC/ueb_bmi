#
# ueb-bmi/src/CMakeLists.txt

cmake_minimum_required(VERSION 3.0)

set (UEB_VERSION 0.1)

set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -std=c++17 -fPIC")
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

# -----------------------------------------------------------------------------
# Find the Boost library and configure usage
set(Boost_USE_STATIC_LIBS OFF)
set(Boost_USE_MULTITHREADED ON)
set(Boost_USE_STATIC_RUNTIME OFF)
find_package(Boost 1.79.0 REQUIRED COMPONENTS serialization)

# uebcxx.pc gives callers of the installed headers (e.g. pymt_ueb) every folder they need:
# bmi_ueb.hxx includes <boost/serialization/access.hpp>, and pymt_ueb links boost_serialization.
set(UEB_PC_CFLAGS "-I${CMAKE_INSTALL_PREFIX}/include")
foreach(dir ${Boost_INCLUDE_DIRS})
  string(APPEND UEB_PC_CFLAGS " -I${dir}")
endforeach()
set(UEB_PC_LIBS "-L${CMAKE_INSTALL_PREFIX}/lib -lbmiuebcxx")
foreach(dir ${Boost_LIBRARY_DIRS})
  string(APPEND UEB_PC_LIBS " -L${dir}")
endforeach()
configure_file (${CMAKE_CURRENT_SOURCE_DIR}/uebcxx.pc.cmake
                ${CMAKE_BINARY_DIR}/uebcxx.pc)

set(bmi_ueb_lib_SRCS "bmi/ControlFile.cxx" "bmi/Watershed.cxx"
	             "bmi/Parameters.cxx"  "bmi/SiteVariables.cxx"
		     "bmi/ForcingVariables.cxx" "bmi/OutControl.cxx"
		     "bmi/bmi_ueb.cxx" "bmi/bmi_ueb.hxx"
                    "ueb/matrixnvector.cpp" "ueb/uebdecls.cpp"
	            "ueb/ncfunctions.cpp" "ueb/uebinputs.cpp"
		    "ueb/uebpgdecls.h" "ueb/snowxv.cpp"
		    "ueb/canopy.cpp" "ueb/snowdgtv.cpp")
if(WIN32)
  add_library(bmiuebcxx ${bmi_ueb_lib_SRCS})
else()
#add_library(bmiuebcxx STATIC ${bmi_ueb_lib_SRCS})
  add_library(bmiuebcxx SHARED ${bmi_ueb_lib_SRCS})
endif()

target_include_directories(bmiuebcxx PRIVATE ueb utilities )
#target_link_libraries(bmiuebcxx -lmpi -lmpicxx -lnetcdf -lhdf5_hl -lhdf5 -lz libcurl.a libpnetcdf.a)
#target_link_libraries(bmiuebcxx -lnetcdf -lhdf5_hl -lhdf5 -lz -lcurl)
#target_link_libraries(bmiuebcxx -lnetcdf -lhdf5_hl -lhdf5 -lz -lcurl)
target_link_libraries(bmiuebcxx -lnetcdf )

add_executable(run_bmiuebcxx bmi/bmi_main.cxx bmi/ControlFile.cxx
	            bmi/Watershed.cxx bmi/Parameters.cxx
		    bmi/SiteVariables.cxx bmi/ForcingVariables.cxx
		    bmi/OutControl.cxx "bmi/bmi_ueb.cxx"
                    "ueb/matrixnvector.cpp" "ueb/uebdecls.cpp"
	            "ueb/ncfunctions.cpp" "ueb/uebpgdecls.h"
		    "ueb/uebinputs.cpp" "ueb/snowxv.cpp" "ueb/canopy.cpp"
		    "ueb/snowdgtv.cpp" )

target_include_directories(run_bmiuebcxx PRIVATE ueb utilities )
#target_link_libraries(run_bmiuebcxx libnetcdf.a -lhdf5_hl -lhdf5 -lz libcurl.a libpnetcdf.a -lmpi -lmpicxx)
#target_link_libraries(run_bmiuebcxx -lnetcdf -lhdf5_hl -lhdf5 -lz -lcurl)
target_link_libraries(run_bmiuebcxx -lnetcdf)

target_link_libraries(run_bmiuebcxx Boost::serialization)

# PUBLIC_HEADER takes one list: repeating the keyword keeps only the last value. The headers
# include each other by bare name, so they are all installed flat into include/ (pymt_ueb and
# other C++ callers build against that folder).
set(bmi_ueb_public_headers
    bmi/bmi_ueb.hxx bmi/vecbuf.hpp
    bmi/ControlFile.hxx bmi/Watershed.hxx bmi/Parameters.hxx
    bmi/SiteVariables.hxx bmi/ForcingVariables.hxx bmi/OutControl.hxx
    ueb/uebpgdecls.h utilities/Logger.hpp)
set_target_properties(bmiuebcxx PROPERTIES PUBLIC_HEADER "${bmi_ueb_public_headers}")

# --- EWTS (installed from nwm-ewts) ---
option(USE_EWTS "Link against the ewts library (nwm-ewts)" OFF)

if(USE_EWTS)
  find_package(ewts CONFIG REQUIRED)

  target_link_libraries(bmiuebcxx
      ewts::ewts_cpp
      "-Wl,--no-as-needed" ewts::ewts_ngen_bridge "-Wl,--as-needed"
  )
  target_compile_definitions(bmiuebcxx PRIVATE UEB_USE_EWTS EWTS_HAVE_NGEN_BRIDGE)

  target_link_libraries(run_bmiuebcxx
      ewts::ewts_cpp
      "-Wl,--no-as-needed" ewts::ewts_ngen_bridge "-Wl,--as-needed"
  )
  target_compile_definitions(run_bmiuebcxx PRIVATE UEB_USE_EWTS EWTS_HAVE_NGEN_BRIDGE)
endif()

include(GNUInstallDirs)

install(
  TARGETS run_bmiuebcxx
  RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
)
install(
  TARGETS bmiuebcxx
  LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
  ARCHIVE DESTINATION ${CMAKE_INSTALL_LIBDIR}
  RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
  PUBLIC_HEADER DESTINATION ${CMAKE_INSTALL_INCLUDEDIR}
)

# bmi_ueb.hxx includes <bmi.hxx>; install it alongside so include/ is self-contained.
foreach(bmicxx_dir ${BMICXX_INCLUDE_DIRS})
  if(EXISTS "${bmicxx_dir}/bmi.hxx")
    install(FILES "${bmicxx_dir}/bmi.hxx" DESTINATION ${CMAKE_INSTALL_INCLUDEDIR})
    break()
  endif()
endforeach()

install(
  FILES ${CMAKE_BINARY_DIR}/uebcxx.pc
  DESTINATION ${CMAKE_INSTALL_LIBDIR}/pkgconfig
)
