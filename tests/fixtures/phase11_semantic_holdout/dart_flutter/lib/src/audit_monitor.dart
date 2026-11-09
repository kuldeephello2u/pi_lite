/// Negative Control: AuditMonitor defines executeTransaction on an unrelated class.
class AuditMonitor {
  final String systemId;

  AuditMonitor({this.systemId = 'audit_primary'});

  /// Unrelated method; negative control.
  bool executeTransaction(String txId, double amount) {
    return txId.isNotEmpty;
  }
}

