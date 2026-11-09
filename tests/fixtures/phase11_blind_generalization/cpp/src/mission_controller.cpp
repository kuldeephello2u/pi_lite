#include "flight_navigation_service.hpp"

namespace aerospace {

class MissionController {
public:
    explicit MissionController(FlightNavigationService navService = FlightNavigationService())
        : navService_(std::move(navService)) {}

    /**
     * Direct method call on FlightNavigationService::plotCourse.
     */
    std::string navigateMission(const std::string& waypoint) {
        return navService_.plotCourse(waypoint);
    }

private:
    FlightNavigationService navService_;
};

} // namespace aerospace

