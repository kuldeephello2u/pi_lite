#include "dsp_pipeline.hpp"
#include "dsp_decoy.hpp"

namespace {
void unreachable_helper() {
    (void)0;
}
}  // namespace

int run_overload_and_static_checks() {
    unreachable_helper();
    int a = audio::dsp::apply_gain(42);
    int b = audio::dsp::apply_gain(10, 2);
    int q = audio::dsp::BiquadFilter::default_q_factor();
    int decoy_q = sandbox_audio::BiquadFilter::default_q_factor();
    return a + b + q + decoy_q;
}

