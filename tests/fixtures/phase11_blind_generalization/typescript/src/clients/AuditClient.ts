import { AuditService } from "../services/AuditService";

export class AuditClient {
  private audit: AuditService;

  constructor() {
    this.audit = new AuditService();
  }

  public auditLog(id: number): boolean {
    return this.audit.emitEvent(id, false);
  }
}

