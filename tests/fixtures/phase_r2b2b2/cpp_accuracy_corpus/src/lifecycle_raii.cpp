#include "telemetry_core.hpp"

int exercise_raii_lifecycle() {
    telemetry::Widget local_w(11);
    telemetry::Widget* heap_w = new telemetry::Widget(22);
    delete heap_w;
    return 0;
}

