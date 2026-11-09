package com.example.flight

interface INavigationReceiver {
    fun calculateTrajectory(waypointId: String): String
}

class AutopilotController(private val receiver: INavigationReceiver) {
    /**
     * Polymorphic indirect dispatch via INavigationReceiver interface.
     */
    fun engage(waypointId: String): String {
        return receiver.calculateTrajectory(waypointId)
    }
}

