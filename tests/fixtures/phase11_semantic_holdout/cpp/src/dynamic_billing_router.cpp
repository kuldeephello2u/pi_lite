#include <string>

namespace healthcare::routing {

using BillingFuncPtr = std::string(*)(void*, const std::string&);

/**
 * Dynamic function pointer candidate dispatcher.
 */
std::string routeDynamic(void* target, BillingFuncPtr fn, const std::string& invoiceId) {
    if (fn != nullptr) {
        return fn(target, invoiceId);
    }
    return "";
}

} // namespace healthcare::routing

