namespace Aerospace.Navigation.Services;

public static class FlightFacade
{
    public static FlightNavigationService PrimaryService { get; } = new FlightNavigationService("facade_flight_service");
}
