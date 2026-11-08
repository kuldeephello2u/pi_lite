#include <string>

namespace dynamic_dispatch {

using FuncPtr = std::string(*)(void*, const std::string&);

/**
 * Dynamic dispatcher using raw function pointer; candidate only.
 */
std::string invokeDynamic(void* target, FuncPtr fn, const std::string& orderId) {
    if (fn != nullptr) {
        return fn(target, orderId);
    }
    return "";
}

} // namespace dynamic_dispatch

