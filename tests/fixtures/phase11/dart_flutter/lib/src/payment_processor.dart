import 'order_service.dart';

abstract class OrderReceiver {
  OrderResult processOrder(String orderId, {Map<String, dynamic>? data});
}

class PaymentProcessor {
  final OrderReceiver receiver;

  PaymentProcessor(this.receiver);

  /// Indirect dispatch via abstract class OrderReceiver.
  OrderResult completePayment(String orderId) {
    return receiver.processOrder(orderId, data: {'paid': true});
  }
}

