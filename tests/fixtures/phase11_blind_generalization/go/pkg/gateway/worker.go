package gateway

import "metrics_gateway/pkg/exporter"

// BatchWorker flushes batched metrics directly to PrometheusExporter.
type BatchWorker struct {
	Sink *exporter.PrometheusExporter
}

// FlushBatch exports a summarized batch metric.
func (w *BatchWorker) FlushBatch(batchName string, total float64) error {
	return w.Sink.ExportMetric(batchName, total)
}
