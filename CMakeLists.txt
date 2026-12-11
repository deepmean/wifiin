cmake_minimum_required(VERSION 3.20)
project(wifiin C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

if (NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

add_executable(wifiin
  src/main.c
  src/usb_rtl8188.c
  src/fwdl.c
  src/init_seq.c
  src/phy8188e.c
  src/txpwr.c
  src/iqk8188e.c
  src/vendor_init.c
  src/rx.c
  src/tx.c
  src/frame.c
  src/pcap.c
)

target_include_directories(wifiin PRIVATE src)

if (MSVC)
  target_compile_options(wifiin PRIVATE /W3 /O2)
  target_compile_definitions(wifiin PRIVATE _CRT_SECURE_NO_WARNINGS)
  # 原生 WinUSB，无第三方依赖
  target_link_libraries(wifiin PRIVATE winusb setupapi)
else()
  message(FATAL_ERROR "wifiin 目前只支持 MSVC（依赖 WinUSB API）")
endif()
