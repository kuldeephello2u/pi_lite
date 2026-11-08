namespace Phase11.Services;

public class OrderService
{
    public string ServiceName { get; }

    public OrderService(string serviceName = "cs_primary_service")
    {
        ServiceName = serviceName;
    }

    /// <summary>
    /// Target method for C# semantic dependency analysis.
    /// </summary>
    public string ProcessOrder(string orderId)
    {
        return $"CS:ORDER:{ServiceName}:{orderId}:PROCESSED";
    }
}

