package exporter

import "testing"

func TestPrometheusExporter_ExportMetric(t *testing.T) {
	exp := NewPrometheusExporter("http://localhost:9090")
	err := exp.ExportMetric("http_requests_total", 42.0)
	if err != nil {
		t.Fatalf("unexpected export error: %v", err)
	}
}
