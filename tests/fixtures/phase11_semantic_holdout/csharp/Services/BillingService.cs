namespace Healthcare.Billing.Services;

public class BillingService
{
    public string ServiceName { get; }

    public BillingService(string serviceName = "healthcare_billing")
    {
        ServiceName = serviceName;
    }

    /// <summary>
    /// Target method for semantic holdout dependency analysis.
    /// </summary>
    public string ProcessInvoice(string invoiceId)
    {
        return $"INVOICE:{ServiceName}:{invoiceId}:PROCESSED";
    }
}
