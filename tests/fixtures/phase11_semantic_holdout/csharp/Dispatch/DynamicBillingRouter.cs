namespace Healthcare.Billing.Dispatch;

public class DynamicBillingRouter
{
    /// <summary>
    /// Dynamic invocation using DLR; candidate only.
    /// </summary>
    public object? RouteDynamic(dynamic target, string invoiceId)
    {
        return target.ProcessInvoice(invoiceId);
    }
}
