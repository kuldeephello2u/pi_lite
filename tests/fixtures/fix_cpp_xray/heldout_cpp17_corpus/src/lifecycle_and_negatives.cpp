#include "storage_engine.hpp"

namespace local_shadow {
void write_block(int id) { (void)id; }
int compute_hash(int x) { return x; }
}  // namespace local_shadow

int raii_and_strings() {
    storage::SessionGuard guard(12);
    const char* doc = "storage::record_metric(1) storage::DiskEngine::default_stride()";
    // storage::DiskEngine::write_block(0);
    (void)doc;
    local_shadow::write_block(5);
    int prefix_val = 200;
    int combined = prefix_val + storage::io::transmit_chunk(10);
    return combined + local_shadow::compute_hash(3);
}

