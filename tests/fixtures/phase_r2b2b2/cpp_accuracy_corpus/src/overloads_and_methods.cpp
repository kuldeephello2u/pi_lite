#include "telemetry_core.hpp"
#include "unrelated_logger.hpp"

int call_scale_int() {
    return telemetry::scale_metric(5);
}

int call_scale_double() {
    return static_cast<int>(telemetry::scale_metric(2.5));
}

int exercise_overloads_and_methods() {
    int s1 = telemetry::compute_score(5);
    telemetry::Widget w(7);
    int wr = w.render(2);
    int wb = telemetry::Widget::default_budget();

    external_log::FakeWidget fw;
    int fr = fw.render(2);
    int fb = external_log::FakeWidget::default_budget();
    return s1 + call_scale_int() + call_scale_double() + wr + wb + fr + fb;
}
