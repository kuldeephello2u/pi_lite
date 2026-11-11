#include "codec.hpp"
#include "telemetry_core.hpp"

int test_pipeline_integration() {
    wire::FrameCodec c;
    int enc = c.encode(10);
    telemetry::FileSink fs;
    fs.write_record("unit_test");
    return enc + telemetry::emit_event(1);
}

