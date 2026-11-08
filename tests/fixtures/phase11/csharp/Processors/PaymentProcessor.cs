namespace Phase11.Processors;

public interface IOrderProcessor
{
    string ProcessOrder(string orderId);
}

public class PaymentProcessor
{
    private readonly IOrderProcessor _processor;

    public PaymentProcessor(IOrderProcessor processor)
    {
        _processor = processor;
    }

    /// <summary>
    /// Indirect dispatch through IOrderProcessor interface.
    /// </summary>
    public string CompletePayment(string orderId)
    {
        return _processor.ProcessOrder(orderId);
    }
}

