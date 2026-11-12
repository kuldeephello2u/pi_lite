#pragma once

#include "storage_engine.hpp"

namespace facade {

using PublicDiskEngine = storage::DiskEngine;
using storage::record_metric;

inline int facade_summary() {
    PublicDiskEngine eng(1024);
    eng.write_block(1);
    return eng.flush_all();
}

}  // namespace facade

