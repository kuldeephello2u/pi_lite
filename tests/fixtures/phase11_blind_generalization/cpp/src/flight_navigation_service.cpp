#include "flight_navigation_service.hpp"

namespace aerospace {

FlightNavigationService::FlightNavigationService(std::string craftId)
    : craftId_(std::move(craftId)) {}

std::string FlightNavigationService::plotCourse(const std::string& waypoint) {
    return "FLIGHT:" + craftId_ + ":" + waypoint + ":NAVIGATED";
}

const std::string& FlightNavigationService::getCraftId() const {
    return craftId_;
}

} // namespace aerospace

