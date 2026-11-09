#include <string>

namespace aerospace::telemetry {

/**
 * Negative Control: TelemetryMonitor in aerospace::telemetry namespace.
 */
class TelemetryMonitor {
public:
    bool plotCourse(const std::string& telemetryId) {
        return !telemetryId.empty();
    }
};

} // namespace aerospace::telemetry

