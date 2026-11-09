package com.example.flight

class MissionController(private val navService: FlightNavigationService = FlightNavigationService()) {
    /**
     * Direct method invocation on FlightNavigationService.calculateTrajectory.
     */
    fun planRoute(waypointId: String): String {
        return navService.calculateTrajectory(waypointId)
    }
}

