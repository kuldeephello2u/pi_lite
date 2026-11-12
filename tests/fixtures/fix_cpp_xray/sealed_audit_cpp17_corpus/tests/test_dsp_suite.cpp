#include "dsp_pipeline.hpp"

int test_biquad_smoke() {
    audio::dsp::BiquadFilter flt(12);
    audio::dsp::Frame f{44100, 1};
    int out = flt.process_frame(f);
    return out + audio::dsp::apply_gain(11);
}

