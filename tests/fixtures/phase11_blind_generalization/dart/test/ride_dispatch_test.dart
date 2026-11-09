import 'package:test/test.dart';
import '../lib/src/ride_dispatch_service.dart';

void main() {
  group('RideDispatchService Tests', () {
    test('dispatchDriver assigns ride correctly', () {
      final service = RideDispatchService();
      final success = service.dispatchDriver('TRIP-101', 'USER-55');
      expect(success, isTrue);
    });
  });
}

