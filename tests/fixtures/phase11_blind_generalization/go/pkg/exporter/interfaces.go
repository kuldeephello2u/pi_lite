package exporter

// MetricBuffer defines buffer flushing behavior.
type MetricBuffer interface {
	FlushMetrics(ctx string) error
}

// MetricExporter embeds MetricBuffer and adds metric export.
// Demonstrates Go interface embedding.
type MetricExporter interface {
	MetricBuffer
	ExportMetric(metricName string, val float64) error
}
