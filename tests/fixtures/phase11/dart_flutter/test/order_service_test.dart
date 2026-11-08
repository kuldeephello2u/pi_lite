import 'package:test/test.dart';
import '../lib/src/order_service.dart';

void main() {
  group('OrderService Tests', () {
    test('processOrder processes correctly', () {
      final service = OrderService(serviceName: 'test_service');
      final result = service.processOrder('ORD-DART-1');
      expect(result.status, equals('PROCESSED'));
      expect(result.orderId, equals('ORD-DART-1'));
    });

    test('default service invariant', () {
      final service = OrderService();
      expect(service.serviceName, equals('dart_primary_service'));
    });
  });
}

