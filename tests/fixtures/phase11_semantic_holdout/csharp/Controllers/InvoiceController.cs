using Healthcare.Billing.Services;

namespace Healthcare.Billing.Controllers;

public class InvoiceController
{
    private readonly BillingService _billingService;

    public InvoiceController(BillingService? billingService = null)
    {
        _billingService = billingService ?? new BillingService();
    }

    /// <summary>
    /// Direct method invocation on BillingService.ProcessInvoice.
    /// </summary>
    public string CreateInvoice(string invoiceId)
    {
        return _billingService.ProcessInvoice(invoiceId);
    }
}
