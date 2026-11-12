#include "storage_engine.hpp"

int clamp_and_buffer(int val) {
    int bounded = storage::bound_clamp<int>(val, 0, 100);
    storage::BlockBuffer<int> buf{bounded};
    buf.push_val(bounded + 1);
    return buf.read_val();
}

void macro_emit_wrapper(int code) {
    STORAGE_RECORD(code);
}

template <typename UnresolvedDevice>
void probe_unresolved_device(UnresolvedDevice* dev) {
    dev->write_block(7);
}

