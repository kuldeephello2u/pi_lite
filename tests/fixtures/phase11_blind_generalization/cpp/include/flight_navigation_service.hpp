#pragma once

#include <string>

namespace aerospace {

class FlightNavigationService {
public:
    explicit FlightNavigationService(std::string craftId = "AERO-PRIMARY-1");

    /**
     * Target method for C++ semantic dependency analysis.
     */
    std::string plotCourse(const std::string& waypoint);

    const std::string& getCraftId() const;

private:
    std::string craftId_;
};

} // namespace aerospace

