# SELFTEST/ — LOOPBACK TRANSMITTER SELF-TEST TARGET (IR OUTPUT).
# This is the ONLY transmit code in this repository (AGENTS.md rule 2). It drives an
# IR LED for bench loopback against our own receiver firmware. It is NOT the receiver
# build, NOT dive equipment, and must never be flashed as the operational capture
# build (that is ../firmware). See selftest/README.md.
cmake_minimum_required(VERSION 3.16)

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(sentinel_loopback_selftest)
