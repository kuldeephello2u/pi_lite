export class AuditService {
  public emitEvent(eventId: number, dryRun: boolean): boolean {
    return eventId > 0 && !dryRun;
  }
}

