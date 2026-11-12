#include "storage_engine.hpp"
#include "decoy_engine.hpp"

using HashOp = int (*)(int);

void dispatch_virtual_engine(storage::IEngine* eng) {
    eng->write_block(42);
}

void dispatch_concrete_disk(storage::DiskEngine* eng) {
    eng->write_block(43);
}

void dispatch_decoy_engine(decoy::FakeEngine* fake) {
    fake->write_block(99);
}

int dispatch_fn_pointer(int seed) {
    HashOp op = &storage::compute_hash;
    return op(seed);
}

