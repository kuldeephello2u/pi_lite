import { MetricEmitter } from "../src/emitters/MetricEmitter";
import { MetricPayload } from "../src/interfaces/ITelemetryEmitter";

declare function test(desc: string, fn: () => void): void;

test("MetricEmitter produces valid ingestion receipt", () => {
  const emitter = new MetricEmitter();
  const payload: MetricPayload = {
    metricName: "cpu_usage",
    value: 42.5,
    timestamp: Date.now(),
  };
  const receipt = emitter.emitEvent("cpu_usage", payload);
  if (!receipt.success) {
    throw new Error("Emission failed");
  }
});

