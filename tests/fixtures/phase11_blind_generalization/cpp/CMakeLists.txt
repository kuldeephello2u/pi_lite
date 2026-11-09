cmake_minimum_required(VERSION 3.15)
project(phase11_blind_generalization_cpp CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

include_directories(include)

add_executable(flight_tests
    tests/test_flight_navigation.cpp
    src/flight_navigation_service.cpp
)

