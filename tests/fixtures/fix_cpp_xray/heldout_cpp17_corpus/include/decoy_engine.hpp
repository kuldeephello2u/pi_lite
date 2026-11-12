#pragma once

namespace decoy {

class FakeEngine {
public:
    static int default_stride() { return 64; }
    void write_block(int id) { (void)id; }
};

inline void record_metric(int code) {
    (void)code;
}

}  // namespace decoy

