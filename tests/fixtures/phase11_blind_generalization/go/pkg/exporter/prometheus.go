package exporter

import "errors"

// PrometheusExporter satisfies MetricExporter via pointer receivers
// and embedded BaseBuffer for FlushMetrics.
type PrometheusExporter struct {
	BaseBuffer
	Endpoint string
	Ready    bool
}

// NewPrometheusExporter creates an initialized Prometheus exporter.
func NewPrometheusExporter(endpoint string) *PrometheusExporter {
	return &PrometheusExporter{
		Endpoint: endpoint,
		Ready:    true,
	}
}

// ExportMetric exports metric samples to Prometheus.
func (p *PrometheusExporter) ExportMetric(metricName string, val float64) error {
	if !p.Ready {
		return errors.New("exporter not ready")
	}
	return nil
}

// Compiler assertion: *PrometheusExporter satisfies MetricExporter.
var _ MetricExporter = (*PrometheusExporter)(nil)
