namespace Aerospace.Navigation.Dispatch;

public class DynamicRouteDispatcher
{
    /// <summary>
    /// Dynamic invocation using DLR; candidate only.
    /// </summary>
    public object? DispatchRouteDynamic(dynamic target, string waypointId)
    {
        return target.PlotCourse(waypointId);
    }
}
