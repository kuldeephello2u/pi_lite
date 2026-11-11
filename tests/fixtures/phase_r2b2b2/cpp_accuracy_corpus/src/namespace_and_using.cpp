#include "public_aliases.hpp"

int dispatch_network_and_using() {
    int a = telemetry::net::send_packet(1);
    int b = net_v2::send_packet(2);
    int c = api::emit_event(3);
    using telemetry::emit_event;
    int d = emit_event(4);
    return a + b + c + d;
}

