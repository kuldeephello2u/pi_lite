using Phase11.Services;

namespace Phase11.Controllers;

public class CheckoutController
{
    private readonly OrderService _orderService;

    public CheckoutController(OrderService? orderService = null)
    {
        _orderService = orderService ?? new OrderService();
    }

    /// <summary>
    /// Direct method invocation on OrderService.ProcessOrder.
    /// </summary>
    public string HandleCheckout(string orderId)
    {
        // Direct call target
        return _orderService.ProcessOrder(orderId);
    }
}

