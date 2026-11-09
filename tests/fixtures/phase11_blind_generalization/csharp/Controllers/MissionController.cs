using Aerospace.Navigation.Services;

namespace Aerospace.Navigation.Controllers;

public class MissionController
{
    private readonly FlightNavigationService _navigationService;

    public MissionController(FlightNavigationService? navigationService = null)
    {
        _navigationService = navigationService ?? new FlightNavigationService();
    }

    /// <summary>
    /// Direct method invocation on FlightNavigationService.PlotCourse.
    /// </summary>
    public string ExecuteMission(string waypointId)
    {
        return _navigationService.PlotCourse(waypointId);
    }
}
