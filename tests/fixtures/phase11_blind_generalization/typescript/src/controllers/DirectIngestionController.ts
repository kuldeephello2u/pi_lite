import { MetricEmitter } from "../emitters/MetricEmitter";
import { MetricPayload, IngestionReceipt } from "../interfaces/ITelemetryEmitter";

export class DirectIngestionController {
  private emitter: MetricEmitter;

  constructor() {
    this.emitter = new MetricEmitter();
  }

  public recordMetric(name: string, val: number): IngestionReceipt {
    const payload: MetricPayload = {
      metricName: name,
      value: val,
      timestamp: Date.now(),
    };
    return this.emitter.emitEvent(name, payload);
  }
}

