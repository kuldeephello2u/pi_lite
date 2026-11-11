#include "telemetry_core.hpp"

namespace telemetry {

int emit_event(int code) { return code + 10; }
int transform_item(int x) { return x * 2; }

int compute_score(int base) { return base * 3; }
int compute_score(int base, int bonus) { return base * 3 + bonus; }

int scale_metric(int v) { return v * 10; }
double scale_metric(double v) { return v * 10.0; }

void FileSink::write_record(const std::string& msg) {
    emit_event(static_cast<int>(msg.size()));
}

Widget::Widget(int id) : id_(id) {}
Widget::~Widget() { emit_event(id_); }
int Widget::render(int layer) { return id_ + layer; }
int Widget::default_budget() { return 64; }

namespace net {
int send_packet(int seq) { return seq + 1; }
}  // namespace net

}  // namespace telemetry

