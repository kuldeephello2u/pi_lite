#include "telemetry_core.hpp"

struct LocalShadow {
    int emit_event(int x) { return x; }
    int transform_item(int x) { return x; }
};

int exercise_negative_text_matches() {
    // Comment mentions: telemetry::emit_event(0); FileSink::write_record("noop");
    const char* s1 = "emit_event(42)";
    const char* s2 = "transform_item(99)";
    int emit_event = static_cast<int>(s1[0] + s2[0]);
    LocalShadow shadow;
    return emit_event + shadow.emit_event(1) + shadow.transform_item(2);
}

