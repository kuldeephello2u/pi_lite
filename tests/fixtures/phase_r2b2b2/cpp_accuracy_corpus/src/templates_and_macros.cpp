#include "telemetry_core.hpp"

int exercise_templates_and_macros() {
    int c = telemetry::clamp_value<int>(15, 0, 10);
    telemetry::Box<int> b{c};
    int u = b.unpack();
    int m = AUDIT_EMIT(u);
#ifdef ENABLE_EXPERIMENTAL_AUDIT
    int cond_res = telemetry::emit_event(777);
    return m + cond_res;
#else
    return m;
#endif
}

