#pragma once
#include <string>

#define AUDIT_EMIT(val) telemetry::emit_event(val)

namespace telemetry {

int emit_event(int code);
int transform_item(int x);

int compute_score(int base);
int compute_score(int base, int bonus);

int scale_metric(int v);
double scale_metric(double v);

template <typename T>
T clamp_value(T v, T lo, T hi) {
    return v < lo ? lo : (v > hi ? hi : v);
}

template <typename T>
struct Box {
    T val;
    T unpack() const { return val; }
};

class ISink {
public:
    virtual ~ISink() = default;
    virtual void write_record(const std::string& msg) = 0;
};

class FileSink : public ISink {
public:
    void write_record(const std::string& msg) override;
};

class Widget {
public:
    explicit Widget(int id);
    ~Widget();
    int render(int layer);
    static int default_budget();
private:
    int id_;
};

namespace net {
int send_packet(int seq);
}  // namespace net

}  // namespace telemetry
