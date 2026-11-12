#include "storage_engine.hpp"
#include "decoy_engine.hpp"

int inspect_real_stride() {
    return storage::DiskEngine::default_stride();
}

int inspect_fake_stride() {
    return decoy::FakeEngine::default_stride();
}

void trigger_int_overload(int code) {
    storage::record_metric(code);
}

void trigger_double_overload(double ratio) {
    storage::record_metric(ratio);
}

void trigger_arity_overload(int code, int flags) {
    storage::record_metric(code, flags);
}

void trigger_decoy_overload(int code) {
    decoy::record_metric(code);
}

