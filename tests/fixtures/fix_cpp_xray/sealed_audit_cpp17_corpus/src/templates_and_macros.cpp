#include "dsp_pipeline.hpp"

#define DSP_AUDIT_ROUTE(ch) audio::dsp::route_packet(ch)

template <typename UnknownFilter>
int probe_unknown_filter(UnknownFilter& uf, const audio::dsp::Frame& f) {
    return uf.process_frame(f);
}

int run_templates_and_macros(audio::dsp::BiquadFilter& flt, const audio::dsp::Frame& f) {
    int base = audio::dsp::run_filter_once(flt, f);
#ifdef ENABLE_EXPERIMENTAL_AUDIT
    base += DSP_AUDIT_ROUTE(99);
#endif
    return base + probe_unknown_filter(flt, f);
}

