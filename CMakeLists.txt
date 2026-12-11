cmake_minimum_required(VERSION 3.20)
project(wifiin C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

if (NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

# --- libusb: use system package if provided, else fetch into build tree ---
find_package(PkgConfig QUIET)
find_path(LIBUSB_INCLUDE_DIR libusb.h PATH_SUFFIXES libusb-1.0)
find_library(LIBUSB_LIBRARY NAMES libusb-1.0 usb-1.0)

if (NOT LIBUSB_INCLUDE_DIR OR NOT LIBUSB_LIBRARY)
  message(STATUS "libusb not found, fetching source")
  include(FetchContent)
  set(LIBUSB_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
  set(LIBUSB_BUILD_TESTS    OFF CACHE BOOL "" FORCE)
  set(LIBUSB_BUILD_TESTING  OFF CACHE BOOL "" FORCE)
  FetchContent_Declare(libusb
    GIT_REPOSITORY https://github.com/libusb/libusb.git
    GIT_TAG        v1.0.27)
  FetchContent_MakeAvailable(libusb)
  set(LIBUSB_INCLUDE_DIR ${libusb_SOURCE_DIR}/libusb)
  set(LIBUSB_LIBRARY usb-1.0)
endif()

add_executable(wifiin
  src/main.c
  src/usb_rtl8188.c
  src/fwdl.c
  src/rx.c
  src/tx.c
  src/frame.c
  src/pcap.c
)

target_include_directories(wifiin PRIVATE src ${LIBUSB_INCLUDE_DIR})
target_link_libraries(wifiin PRIVATE ${LIBUSB_LIBRARY})

if (MSVC)
  target_compile_options(wifiin PRIVATE /W3 /O2)
  target_compile_definitions(wifiin PRIVATE _CRT_SECURE_NO_WARNINGS)
endif()

