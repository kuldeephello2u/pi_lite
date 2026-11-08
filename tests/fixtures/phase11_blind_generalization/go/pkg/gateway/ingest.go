package gateway

import "metrics_gateway/pkg/exporter"

// IngestHandler receives metrics and forwards them directly to PrometheusExporter.
type IngestHandler struct {
	Exporter *exporter.PrometheusExporter
}

// Ingest forwards a single metric directly.
func (h *IngestHandler) Ingest(metric string, value float64) error {
	return h.Exporter.ExportMetric(metric, value)
}
