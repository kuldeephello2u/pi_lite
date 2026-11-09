package com.example.telemetry

class TelemetryMonitor {
    /**
     * Unrelated same-name method in telemetry package (negative control).
     */
    fun calculateTrajectory(waypointId: String): String {
        return "TELEMETRY:WAYPOINT"
    }
}

