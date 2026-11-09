namespace Aerospace.Navigation.Processors;

public interface INavigationContract
{
    string PlotCourse(string waypointId);
}

public class RouteProcessor
{
    private readonly INavigationContract _contract;

    public RouteProcessor(INavigationContract contract)
    {
        _contract = contract;
    }

    /// <summary>
    /// Indirect dispatch through INavigationContract interface.
    /// </summary>
    public string NavigateWaypoint(string waypointId)
    {
        return _contract.PlotCourse(waypointId);
    }
}
