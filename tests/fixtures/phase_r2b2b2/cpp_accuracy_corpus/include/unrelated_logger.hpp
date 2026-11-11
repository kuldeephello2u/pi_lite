#pragma once
#include <string>

namespace external_log {

class IUnrelatedLogger {
public:
    virtual ~IUnrelatedLogger() = default;
    virtual void write_record(const std::string& msg) = 0;
};

class UnrelatedSink : public IUnrelatedLogger {
public:
    void write_record(const std::string&) override {}
};

class FakeWidget {
public:
    int render(int layer) { return layer + 1; }
    static int default_budget() { return 0; }
};

}  // namespace external_log
