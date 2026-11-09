import 'service_target.dart';

class NullableOrderConsumer {
  final TargetOrderService? nullableService;
  NullableOrderConsumer(this.nullableService);

  void handleOrder() {
    nullableService?.executeOrder('ORD-NULLABLE');
  }
}

