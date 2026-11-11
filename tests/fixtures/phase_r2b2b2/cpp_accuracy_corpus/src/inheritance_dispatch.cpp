#include "telemetry_core.hpp"
#include "unrelated_logger.hpp"

void dispatch_virtual_sink(telemetry::ISink* base_sink) {
    base_sink->write_record("virtual");
}

void dispatch_concrete_sink(telemetry::FileSink& fs) {
    fs.write_record("concrete");
}

void dispatch_unrelated_logger(external_log::IUnrelatedLogger* logger) {
    logger->write_record("unrelated");
}
