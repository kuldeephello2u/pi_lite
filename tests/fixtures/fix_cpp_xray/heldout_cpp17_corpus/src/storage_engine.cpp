#include "storage_engine.hpp"

namespace storage {

DiskEngine::DiskEngine(int sector_size) : sector_size_(sector_size) {}

void DiskEngine::write_block(int block_id) {
    (void)sector_size_;
    record_metric(block_id);
}

int DiskEngine::flush_all() {
    return compute_hash(sector_size_);
}

int DiskEngine::default_stride() {
    return 4096;
}

SessionGuard::SessionGuard(int session_id) : session_id_(session_id) {
    record_metric(session_id_);
}

SessionGuard::~SessionGuard() = default;

void record_metric(int code) {
    (void)code;
}

void record_metric(double ratio) {
    (void)ratio;
}

void record_metric(int code, int flags) {
    (void)code;
    (void)flags;
}

int compute_hash(int seed) {
    return seed * 31 + 7;
}

namespace io {
auto transmit_chunk(int bytes) -> int {
    return bytes > 0 ? bytes : 0;
}
}  // namespace io

int fallback_probe() {
#ifdef ENABLE_STORAGE_FALLBACK
    record_metric(909);
    return 1;
#else
    return 0;
#endif
}

}  // namespace storage

