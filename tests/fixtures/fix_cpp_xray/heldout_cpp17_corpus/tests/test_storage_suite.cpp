#include "storage_engine.hpp"

void test_storage_flow() {
    storage::DiskEngine eng(512);
    eng.write_block(88);
    storage::record_metric(5);
    (void)storage::io::transmit_chunk(32);
}

