/**
 * Negative Control: AuditLogger defines processOrder on an unrelated class.
 */
export class AuditLogger {
  public channel: string;

  constructor(channel: string = "ts_audit") {
    this.channel = channel;
  }

  /**
   * Negative control: identical name processOrder but completely distinct type and module.
   */
  public processOrder(auditLogId: string): boolean {
    return auditLogId.length > 0;
  }
}

