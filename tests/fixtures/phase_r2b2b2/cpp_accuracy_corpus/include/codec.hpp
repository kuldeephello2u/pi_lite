#pragma once

namespace wire {

class FrameCodec {
public:
    int encode(int payload);
    int decode(int wire_val);
};

}  // namespace wire

