import { ITelemetryEmitter, MetricPayload, IngestionReceipt } from "../interfaces/ITelemetryEmitter";

export class PolymorphicDispatcher {
  constructor(private emitter: ITelemetryEmitter) {}

  public dispatchTelemetry(eventName: string, payload: MetricPayload): IngestionReceipt {
    return this.emitter.emitEvent(eventName, payload);
  }
}

