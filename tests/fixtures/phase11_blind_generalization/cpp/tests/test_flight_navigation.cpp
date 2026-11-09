#include "flight_navigation_service.hpp"
#include <cassert>
#include <iostream>

void testPlotCourse() {
    aerospace::FlightNavigationService service("ASTRO-9");
    std::string result = service.plotCourse("WAYPOINT-ALPHA-01");
    assert(result.find("WAYPOINT-ALPHA-01") != std::string::npos);
}

void testInvariant() {
    aerospace::FlightNavigationService service;
    assert(service.getCraftId() == "AERO-PRIMARY-1");
}

int main() {
    testPlotCourse();
    testInvariant();
    std::cout << "All C++ blind navigation tests passed.\n";
    return 0;
}

