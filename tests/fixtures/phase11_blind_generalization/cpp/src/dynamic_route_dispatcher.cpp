#include <string>

namespace aerospace::routing {

using RouteFuncPtr = std::string(*)(void*, const std::string&);

/**
 * Dynamic function pointer candidate dispatcher.
 */
std::string routeDynamic(void* target, RouteFuncPtr fn, const std::string& waypoint) {
    if (fn != nullptr) {
        return fn(target, waypoint);
    }
    return "";
}

} // namespace aerospace::routing

