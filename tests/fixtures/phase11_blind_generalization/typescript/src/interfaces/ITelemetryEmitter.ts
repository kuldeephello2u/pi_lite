export interface MetricPayload {
  metricName: string;
  value: number;
  timestamp: number;
}

export interface IngestionReceipt {
  eventId: string;
  ingestedAt: number;
  success: boolean;
}

export interface ITelemetryEmitter {
  emitEvent(eventName: string, payload: MetricPayload): IngestionReceipt;
}

