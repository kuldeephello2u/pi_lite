#include "telemetry_core.hpp"

using TransformFn = int (*)(int);

int invoke_via_fn_pointer(int v) {
    TransformFn cb = &telemetry::transform_item;
    return cb(v);
}

template <typename UnknownSink>
void dispatch_unresolved_template_receiver(UnknownSink* sink) {
    sink->write_record("opaque");
}

