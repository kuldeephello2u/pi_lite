package com.example.flight

class FlightNavigationService(val callsign: String = "NAV-01") : INavigationReceiver {
    /**
     * Primary target method for FlightNavigationService.
     */
    override fun calculateTrajectory(waypointId: String): String {
        return "TRAJECTORY:$callsign:$waypointId:CALCULATED"
    }
}

/**
 * Extension method on FlightNavigationService with identical name.
 * Member method above MUST take strict precedence in Kotlin static dispatch!
 */
fun FlightNavigationService.calculateTrajectory(waypointId: String): String {
    return "EXTENSION_SHADOWED"
}

