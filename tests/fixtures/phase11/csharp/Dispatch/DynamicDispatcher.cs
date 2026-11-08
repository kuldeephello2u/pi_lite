namespace Phase11.Dispatch;

public class DynamicDispatcher
{
    /// <summary>
    /// Dynamic invocation using DLR (dynamic language runtime); candidate only.
    /// </summary>
    public object? InvokeDynamic(dynamic target, string orderId)
    {
        // Dynamic method resolution
        return target.ProcessOrder(orderId);
    }
}

