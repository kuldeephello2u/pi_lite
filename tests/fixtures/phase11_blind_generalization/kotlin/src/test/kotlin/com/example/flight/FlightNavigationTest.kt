package com.example.flight

import kotlin.test.Test
import kotlin.test.assertEquals

class FlightNavigationTest {
    @Test
    fun testCalculateTrajectory() {
        val service = FlightNavigationService("test_nav")
        val result = service.calculateTrajectory("WP-ALPHA")
        assertEquals("TRAJECTORY:test_nav:WP-ALPHA:CALCULATED", result)
    }
}

