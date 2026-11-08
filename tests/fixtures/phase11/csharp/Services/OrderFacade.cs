namespace Phase11.Services;

public static class OrderFacade
{
    public static OrderService DefaultService { get; } = new OrderService("facade_service");
}

