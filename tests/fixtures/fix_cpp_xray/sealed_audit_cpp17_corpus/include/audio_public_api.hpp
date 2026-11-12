#pragma once

#include "dsp_pipeline.hpp"

namespace audio::api {

using PrimaryFilter = audio::dsp::BiquadFilter;
using audio::dsp::apply_gain;

}  // namespace audio::api

