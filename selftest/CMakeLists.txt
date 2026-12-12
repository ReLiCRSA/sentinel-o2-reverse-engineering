cmake_minimum_required(VERSION 3.16)

# Monitor-only rule (AGENTS.md): this is the ONLY build target in the repo that
# transmits. It uses nothing from the capture project; keeping the two builds
# fully separate is part of the safety design.

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(sentinel_ir_selftest)
