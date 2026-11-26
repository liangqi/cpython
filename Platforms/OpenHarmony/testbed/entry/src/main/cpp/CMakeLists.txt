cmake_minimum_required(VERSION 3.5.0)
project(testbed C)

# The Python headers and libpython are copied here by
# `python3 Platforms/OpenHarmony test --prepare-only`.
set(PYTHON_LIBS_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../../../libs/${OHOS_ARCH})
file(GLOB PYTHON_INCLUDE_DIR ${CMAKE_CURRENT_SOURCE_DIR}/include/python3.*)

add_library(testbed SHARED testbed.c)
target_include_directories(testbed PRIVATE ${PYTHON_INCLUDE_DIR})
target_link_libraries(testbed PUBLIC
    libace_napi.z.so
    libhilog_ndk.z.so
    ${PYTHON_LIBS_DIR}/libpython3.so
)
file(GLOB PYTHON_LIBRARY ${PYTHON_LIBS_DIR}/libpython3.*.so)
target_link_libraries(testbed PUBLIC ${PYTHON_LIBRARY})
