import { MetricPayload, IngestionReceipt } from "../interfaces/ITelemetryEmitter";

// Compatible class without explicit implements clause
export class CompatibleCustomEmitter {
  public emitEvent(eventName: string, payload: MetricPayload): IngestionReceipt {
    return {
      eventId: `CUSTOM-${eventName}-${payload.value}`,
      ingestedAt: payload.timestamp,
      success: true,
    };
  }
}

