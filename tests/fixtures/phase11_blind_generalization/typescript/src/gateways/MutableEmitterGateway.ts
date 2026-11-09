import { MetricEmitter } from "../emitters/MetricEmitter";
import { MetricPayload, IngestionReceipt } from "../interfaces/ITelemetryEmitter";

export class MutableEmitterGateway {
  private emitter: MetricEmitter = new MetricEmitter();

  public setEmitter(newEmitter: MetricEmitter): void {
    this.emitter = newEmitter;
  }

  public recordWithMutable(name: string, payload: MetricPayload): IngestionReceipt {
    return this.emitter.emitEvent(name, payload);
  }
}

