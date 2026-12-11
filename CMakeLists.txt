cmake_minimum_required(VERSION 3.20)
project(wifiin C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

if (NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

option(WIFIIN_BUNDLED_LIBUSB "Build libusb from -DLIBUSB_SRC as a subproject" OFF)

if (WIFIIN_BUNDLED_LIBUSB)
  if (NOT LIBUSB_SRC)
    message(FATAL_ERROR "set -DLIBUSB_SRC=<path to libusb source root>")
  endif()
  set(LIBUSB_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
  set(LIBUSB_BUILD_TESTS    OFF CACHE BOOL "" FORCE)
  add_subdirectory(${LIBUSB_SRC} ${CMAKE_BINARY_DIR}/libusb)
  set(LIBUSB_TARGET usb-1.0)
  message(STATUS "libusb: bundled from ${LIBUSB_SRC}")
else()
  find_path(LIBUSB_INCLUDE_DIR libusb.h PATH_SUFFIXES libusb-1.0)
  find_library(LIBUSB_LIBRARY NAMES libusb-1.0 usb-1.0)
  if (NOT LIBUSB_INCLUDE_DIR OR NOT LIBUSB_LIBRARY)
    message(FATAL_ERROR "libusb not found; pass -DWIFIIN_BUNDLED_LIBUSB=ON -DLIBUSB_SRC=...")
  endif()
  set(LIBUSB_TARGET ${LIBUSB_LIBRARY})
  message(STATUS "libusb: ${LIBUSB_LIBRARY}")
endif()

add_executable(wifiin
  src/main.c
  src/usb_rtl8188.c
  src/fwdl.c
  src/init_seq.c
  src/rx.c
  src/tx.c
  src/frame.c
  src/pcap.c
)

target_include_directories(wifiin PRIVATE src ${LIBUSB_INCLUDE_DIR})
target_link_libraries(wifiin PRIVATE ${LIBUSB_TARGET})

if (MSVC)
  target_compile_options(wifiin PRIVATE /W3 /O2)
  target_compile_definitions(wifiin PRIVATE _CRT_SECURE_NO_WARNINGS)
endif()
