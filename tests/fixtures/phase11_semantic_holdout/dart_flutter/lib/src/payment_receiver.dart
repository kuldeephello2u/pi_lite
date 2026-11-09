class PaymentResult {
  final String status;
  final String txId;
  final double amount;

  PaymentResult({
    required this.status,
    required this.txId,
    required this.amount,
  });
}

abstract class IPaymentReceiver {
  PaymentResult executeTransaction(String txId, double amount);
}

