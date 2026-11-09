namespace Healthcare.Billing.Services;

public static class BillingFacade
{
    public static BillingService DefaultService { get; } = new BillingService("facade_service");
}
