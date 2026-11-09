using Aerospace.Navigation.Services;

namespace Aerospace.Navigation.Tests;

public class FlightNavigationTests
{
    public void TestPlotCourse()
    {
        var service = new FlightNavigationService("test_orbital_core");
        var result = service.PlotCourse("WPT-ALPHA-9");
        if (!result.Contains("WPT-ALPHA-9"))
        {
            throw new System.Exception("Navigation course test failed");
        }
    }
}
