namespace Aerospace.Navigation.Services;

public class FlightNavigationService
{
    public string SystemCallsign { get; }

    public FlightNavigationService(string callsign = "nav_orbital_core")
    {
        SystemCallsign = callsign;
    }

    /// <summary>
    /// Target method for blind generalization dependency analysis.
    /// </summary>
    public string PlotCourse(string waypointId)
    {
        return $"COURSE:{SystemCallsign}:{waypointId}:LOCKED";
    }
}
