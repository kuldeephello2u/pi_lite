#include <string>

namespace audit {

/**
 * Negative Control: AuditLogger defines processOrder in unrelated namespace audit.
 */
class AuditLogger {
public:
    explicit AuditLogger(std::string channel = "cpp_audit")
        : channel_(std::move(channel)) {}

    /**
     * Negative control: identical method name processOrder but in namespace audit.
     */
    bool processOrder(const std::string& auditId) {
        return !auditId.empty();
    }

private:
    std::string channel_;
};

} // namespace audit

