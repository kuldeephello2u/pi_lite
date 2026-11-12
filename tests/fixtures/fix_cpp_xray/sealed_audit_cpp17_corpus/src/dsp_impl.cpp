#include "dsp_pipeline.hpp"
#include "dsp_decoy.hpp"

namespace audio::dsp {

BiquadFilter::BiquadFilter(int q) : q_(q) {}

int BiquadFilter::process_frame(const Frame& f) {
    return f.sample_rate + f.channels + q_;
}

int BiquadFilter::default_q_factor() {
    return 7;
}

int apply_gain(int sample) {
    return sample * 2;
}

int apply_gain(int sample, int scale, int bias) {
    return sample * scale + bias;
}

int route_packet(int channel) {
    return channel + 100;
}

}  // namespace audio::dsp

namespace sandbox_audio {

int BiquadFilter::process_frame(int x) {
    return x * 3;
}

int BiquadFilter::default_q_factor() {
    return 99;
}

}  // namespace sandbox_audio

