/// Unrelated class with same method names (negative control)
class UnrelatedTelemetryAudit {
  String formatCurrency() => 'INVALID_CURRENCY';
  String getOperationStatus() => 'INVALID_STATUS';
  void executeOrder(String id) {}
}

