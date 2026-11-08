/// Negative Control: AuditLogger defines processOrder on an unrelated class.
class AuditLogger {
  final String channel;

  AuditLogger({this.channel = 'dart_audit'});

  /// Negative control: identical method name processOrder but unrelated to OrderService.
  bool processOrder(String auditLogId) {
    return auditLogId.isNotEmpty;
  }
}

