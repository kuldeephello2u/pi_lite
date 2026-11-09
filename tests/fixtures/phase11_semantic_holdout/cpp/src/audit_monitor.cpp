#include <string>

namespace healthcare::audit {

/**
 * Negative Control: AuditMonitor in healthcare::audit namespace.
 */
class AuditMonitor {
public:
    bool processInvoice(const std::string& auditId) {
        return !auditId.empty();
    }
};

} // namespace healthcare::audit

