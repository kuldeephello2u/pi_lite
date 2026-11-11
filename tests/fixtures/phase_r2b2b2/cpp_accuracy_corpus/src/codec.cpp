#include "codec.hpp"
#include "telemetry_core.hpp"

namespace wire {

int FrameCodec::encode(int payload) {
    return telemetry::emit_event(payload + 1);
}

int FrameCodec::decode(int wire_val) {
    return wire_val - 1;
}

int codec_roundtrip(FrameCodec& c, int v) {
    return c.decode(c.encode(v));
}

}  // namespace wire

