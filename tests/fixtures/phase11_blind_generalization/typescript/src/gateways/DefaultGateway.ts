import { MetricEmitter } from "../emitters/MetricEmitter";
import { MetricPayload, IngestionReceipt } from "../interfaces/ITelemetryEmitter";

export class DefaultGateway {
  constructor(public emitter: MetricEmitter = new MetricEmitter()) {}

  public processTelemetry(name: string, payload: MetricPayload): IngestionReceipt {
    return this.emitter.emitEvent(name, payload);
  }
}

