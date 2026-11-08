class OrderResult {
  final String status;
  final String orderId;
  final String service;

  OrderResult({
    required this.status,
    required this.orderId,
    required this.service,
  });
}

class OrderService {
  final String serviceName;

  OrderService({this.serviceName = 'dart_primary_service'});

  /// Target method for Dart semantic dependency analysis.
  OrderResult processOrder(String orderId, {Map<String, dynamic>? data}) {
    return OrderResult(
      status: 'PROCESSED',
      orderId: orderId,
      service: serviceName,
    );
  }
}

