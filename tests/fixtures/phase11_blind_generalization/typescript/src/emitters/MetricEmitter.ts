import { ITelemetryEmitter, MetricPayload, IngestionReceipt } from "../interfaces/ITelemetryEmitter";

export class MetricEmitter implements ITelemetryEmitter {
  public emitEvent(eventName: string, payload: MetricPayload): IngestionReceipt {
    return {
      eventId: `EVT-${Date.now()}-${eventName}`,
      ingestedAt: payload.timestamp || Date.now(),
      success: true,
    };
  }
}

