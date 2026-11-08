using Phase11.Services;

namespace Phase11.Tests;

public class OrderServiceTests
{
    public void TestProcessOrder()
    {
        var service = new OrderService("test_service");
        var result = service.ProcessOrder("ORD-CS-1");
        if (!result.Contains("ORD-CS-1"))
        {
            throw new Exception("Test failed");
        }
    }

    public void TestInvariant()
    {
        var service = new OrderService();
        if (service.ServiceName != "cs_primary_service")
        {
            throw new Exception("Invariant violated");
        }
    }
}

