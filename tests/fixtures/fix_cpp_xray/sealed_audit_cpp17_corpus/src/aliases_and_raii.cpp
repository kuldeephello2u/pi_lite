#include <memory>
#include "audio_public_api.hpp"

int run_aliased_pipeline() {
    namespace adsp = audio::dsp;
    int routed = adsp::route_packet(3);
    auto flt = std::make_unique<audio::api::PrimaryFilter>(8);
    adsp::Frame f{48000, 2};
    int processed = flt->process_frame(f);
    int gained = audio::api::apply_gain(7);
    return routed + processed + gained;
}

