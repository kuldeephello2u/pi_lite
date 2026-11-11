#pragma once
#include "telemetry_core.hpp"

namespace api {

using ExportedSink = telemetry::FileSink;
using telemetry::emit_event;

}  // namespace api

namespace net_v2 = telemetry::net;

