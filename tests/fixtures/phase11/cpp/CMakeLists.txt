cmake_minimum_required(VERSION 3.20)
project(Phase11FixtureCpp VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

include_directories(include)

add_library(order_lib
    src/order_service.cpp
    src/checkout_controller.cpp
    src/payment_processor.cpp
    src/audit_logger.cpp
    src/dynamic_dispatcher.cpp
)

add_executable(run_tests tests/test_order_service.cpp)
target_link_libraries(run_tests PRIVATE order_lib)

