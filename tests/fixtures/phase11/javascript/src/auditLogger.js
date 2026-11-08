/**
 * Negative Control: AuditLogger defines processOrder on an unrelated class.
 */
export class AuditLogger {
  constructor(channel = "console") {
    this.channel = channel;
  }

  /**
   * Negative control: identical name processOrder but unrelated to OrderService.
   */
  processOrder(auditLogId, eventData = {}) {
    return true;
  }
}

