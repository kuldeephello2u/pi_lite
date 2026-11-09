import 'payment_receiver.dart';

class SettlementService {
  final IPaymentReceiver receiver;

  SettlementService(this.receiver);

  PaymentResult settle(String txId, double amount) {
    return receiver.executeTransaction(txId, amount);
  }
}

