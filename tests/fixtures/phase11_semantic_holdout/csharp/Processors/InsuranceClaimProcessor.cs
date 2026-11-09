namespace Healthcare.Billing.Processors;

public interface IBillingReceiver
{
    string ProcessInvoice(string invoiceId);
}

public class InsuranceClaimProcessor
{
    private readonly IBillingReceiver _receiver;

    public InsuranceClaimProcessor(IBillingReceiver receiver)
    {
        _receiver = receiver;
    }

    /// <summary>
    /// Indirect dispatch through IBillingReceiver interface.
    /// </summary>
    public string ProcessClaim(string claimId)
    {
        return _receiver.ProcessInvoice(claimId);
    }
}
