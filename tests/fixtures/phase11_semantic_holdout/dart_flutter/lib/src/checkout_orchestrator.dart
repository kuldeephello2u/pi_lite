import 'payment_gateway.dart';
import 'payment_receiver.dart';

class CheckoutOrchestrator {
  final PaymentGateway gateway;

  CheckoutOrchestrator(this.gateway);

  PaymentResult processCheckout(String txId, double amount) {
    return gateway.executeTransaction(txId, amount);
  }
}

