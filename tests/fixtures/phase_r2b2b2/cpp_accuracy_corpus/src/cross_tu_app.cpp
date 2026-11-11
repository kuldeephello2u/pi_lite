#include "codec.hpp"
#include "public_aliases.hpp"

int run_cross_tu_pipeline(int input) {
    wire::FrameCodec codec;
    int encoded = codec.encode(input);
    telemetry::FileSink sink;
    sink.write_record("pipeline");
    return encoded + api::emit_event(input);
}

