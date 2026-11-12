#pragma once

#include <string>

#define STORAGE_RECORD(val) storage::record_metric(val)

namespace storage {

class IEngine {
public:
    virtual ~IEngine() = default;
    virtual void write_block(int block_id) = 0;
    virtual int flush_all() = 0;
};

class DiskEngine : public IEngine {
public:
    explicit DiskEngine(int sector_size = 512);
    void write_block(int block_id) override;
    int flush_all() override;
    static int default_stride();

private:
    int sector_size_;
};

template <typename T>
class BlockBuffer {
public:
    explicit BlockBuffer(T init) : value_(init) {}
    void push_val(T next) { value_ = next; }
    T read_val() const { return value_; }

private:
    T value_;
};

class SessionGuard {
public:
    explicit SessionGuard(int session_id);
    ~SessionGuard();

private:
    int session_id_;
};

void record_metric(int code);
void record_metric(double ratio);
void record_metric(int code, int flags);
int compute_hash(int seed);

template <typename T>
T bound_clamp(T v, T lo, T hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

namespace io {
auto transmit_chunk(int bytes) -> int;
}  // namespace io

}  // namespace storage

