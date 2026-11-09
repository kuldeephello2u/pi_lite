import 'payment_receiver.dart';

class PaymentGateway implements IPaymentReceiver {
  final String merchantId;

  PaymentGateway({this.merchantId = 'merchant_primary'});

  @override
  PaymentResult executeTransaction(String txId, double amount) {
    return PaymentResult(
      status: 'SETTLED',
      txId: txId,
      amount: amount,
    );
  }
}

