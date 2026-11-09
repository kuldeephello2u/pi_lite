using Healthcare.Billing.Services;

namespace Healthcare.Billing.Tests;

public class BillingServiceTests
{
    public void TestProcessInvoice()
    {
        var service = new BillingService("test_service");
        var result = service.ProcessInvoice("INV-2026-001");
        if (!result.Contains("INV-2026-001"))
        {
            throw new System.Exception("Test failed");
        }
    }
}
