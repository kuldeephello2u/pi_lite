cmake_minimum_required(VERSION 3.15)
project(phase11_semantic_holdout_cpp CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

include_directories(include)

add_executable(billing_tests
    tests/test_billing_service.cpp
    src/billing_service.cpp
)

