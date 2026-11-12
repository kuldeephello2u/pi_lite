#include "dsp_pipeline.hpp"
#include "dsp_decoy.hpp"

int dispatch_virtual_filter(audio::dsp::IFilter* ptr, const audio::dsp::Frame& f) {
    return ptr->process_frame(f);
}

int dispatch_concrete_filter(const audio::dsp::Frame& f) {
    audio::dsp::BiquadFilter flt(4);
    return flt.process_frame(f);
}

int dispatch_decoy_filter() {
    sandbox_audio::BiquadFilter dec;
    return dec.process_frame(1);
}

int dispatch_callback(int (*cb)(int), int v) {
    return cb(v);
}

int exercise_callback() {
    return dispatch_callback(&audio::dsp::apply_gain, 5);
}

