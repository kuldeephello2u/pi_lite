import { AuditLogger } from "../services/auditLogger";

export class AuditClient {
  private logger: AuditLogger;

  constructor(l: AuditLogger) {
    this.logger = l;
  }

  public record(id: string): boolean {
    return this.logger.processPayment(id, Date.now());
  }
}

