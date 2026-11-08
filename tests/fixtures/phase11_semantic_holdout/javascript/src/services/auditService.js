/**
 * Negative Control: AuditService defines dispatchNotification on an unrelated class.
 * Must be 100% rejected from EmailTransport.dispatchNotification dependencies.
 */
export class AuditService {
  constructor(auditSink = "stdout") {
    this.auditSink = auditSink;
  }

  /**
   * Same-name negative control: identical method name dispatchNotification.
   */
  dispatchNotification(auditLogId, eventData = {}) {
    return {
      logged: true,
      auditSink: this.auditSink,
      auditLogId,
    };
  }
}
