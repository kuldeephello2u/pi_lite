import 'order_service.dart';

class CheckoutController {
  final OrderService orderService;

  CheckoutController({OrderService? orderService})
      : orderService = orderService ?? OrderService();

  /// Direct method call on OrderService.processOrder.
  OrderResult handleCheckout(String orderId) {
    // Direct call target
    return orderService.processOrder(orderId, data: {'origin': 'checkout'});
  }
}

