#include "decoy_engine.hpp"

int load_decoy_only() {
    decoy::FakeEngine f;
    f.write_block(1);
    return decoy::FakeEngine::default_stride();
}

