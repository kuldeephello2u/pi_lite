package pipeline

import "metrics_gateway/pkg/exporter"

// StreamDispatcher dispatches streaming telemetry via MetricExporter interface.
type StreamDispatcher struct {
	Out exporter.MetricExporter
}

// DispatchStream dispatches metric stream through MetricExporter.
func (d *StreamDispatcher) DispatchStream(name string, val float64) error {
	return d.Out.ExportMetric(name, val)
}
