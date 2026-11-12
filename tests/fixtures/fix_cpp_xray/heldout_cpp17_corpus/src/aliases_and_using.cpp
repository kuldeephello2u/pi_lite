#include "storage_engine.hpp"
#include "public_facade.hpp"

namespace io_v2 = storage::io;

int send_via_ns_alias(int payload) {
    return io_v2::transmit_chunk(payload);
}

void send_via_local_using(int code) {
    using storage::record_metric;
    record_metric(code);
}

void send_via_facade_using(int code) {
    facade::record_metric(code);
}

void send_via_using_namespace(int code) {
    using namespace storage;
    record_metric(code);
}

