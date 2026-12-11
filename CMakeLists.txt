cmake_minimum_required(VERSION 3.20)
project(wifiin C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

if (NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

# --- libusb: pass -DLIBUSB_INCLUDE_DIR=... -DLIBUSB_LIBRARY=... (see CI) ---
find_path(LIBUSB_INCLUDE_DIR libusb.h PATH_SUFFIXES libusb-1.0)
find_library(LIBUSB_LIBRARY NAMES libusb-1.0 usb-1.0)

if (NOT LIBUSB_INCLUDE_DIR OR NOT LIBUSB_LIBRARY)
  message(FATAL_ERROR
    "libusb not found. Build it first and pass:\n"
    "  -DLIBUSB_INCLUDE_DIR=<libusb>/libusb\n"
    "  -DLIBUSB_LIBRARY=<libusb>/build/src/Release/usb-1.0.lib")
endif()
message(STATUS "libusb include: ${LIBUSB_INCLUDE_DIR}")
message(STATUS "libusb library: ${LIBUSB_LIBRARY}")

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
target_link_libraries(wifiin PRIVATE ${LIBUSB_LIBRARY})

if (MSVC)
  target_compile_options(wifiin PRIVATE /W3 /O2)
  target_compile_definitions(wifiin PRIVATE _CRT_SECURE_NO_WARNINGS)
endif()
