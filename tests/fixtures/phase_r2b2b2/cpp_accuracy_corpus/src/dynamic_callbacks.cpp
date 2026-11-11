#include "telemetry_core.hpp"

using DynamicCallback = int (*)(int);

int run_dynamic_dispatch(int seed) {
    DynamicCallback handler = &telemetry::transform_item;
    return handler(seed);
}

