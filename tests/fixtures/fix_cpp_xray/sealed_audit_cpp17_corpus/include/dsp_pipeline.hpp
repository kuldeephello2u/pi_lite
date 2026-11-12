#pragma once

namespace audio::dsp {

struct Frame {
    int sample_rate;
    int channels;
};

class IFilter {
public:
    virtual ~IFilter() = default;
    virtual int process_frame(const Frame& f) = 0;
};

class BiquadFilter final : public IFilter {
public:
    explicit BiquadFilter(int q);
    int process_frame(const Frame& f) override;
    static int default_q_factor();

private:
    int q_;
};

int apply_gain(int sample);
int apply_gain(int sample, int scale, int bias = 0);
int route_packet(int channel);

template <typename FilterT>
int run_filter_once(FilterT& filt, const Frame& f) {
    return filt.process_frame(f);
}

}  // namespace audio::dsp

