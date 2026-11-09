import 'package:test/test.dart';
import '../lib/src/payment_gateway.dart';

void main() {
  group('PaymentGateway Tests', () {
    test('executeTransaction settles payment', () {
      final gateway = PaymentGateway(merchantId: 'test_merchant');
      final result = gateway.executeTransaction('TX-100', 49.99);
      expect(result.status, equals('SETTLED'));
      expect(result.txId, equals('TX-100'));
      expect(result.amount, equals(49.99));
    });
  });
}

