#pragma once

namespace sandbox_audio {

class IFilter {
public:
    virtual ~IFilter() = default;
    virtual int process_frame(int x) = 0;
};

class BiquadFilter : public IFilter {
public:
    int process_frame(int x) override;
    static int default_q_factor();
};

}  // namespace sandbox_audio

