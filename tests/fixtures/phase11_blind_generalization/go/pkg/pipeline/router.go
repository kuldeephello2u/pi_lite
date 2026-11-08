package pipeline

import "metrics_gateway/pkg/exporter"

// PipelineRouter dispatches metrics polymorphically through the MetricExporter interface.
type PipelineRouter struct {
	Backend exporter.MetricExporter
}

// RouteMetric dispatches via MetricExporter interface.
func (r *PipelineRouter) RouteMetric(name string, val float64) error {
	return r.Backend.ExportMetric(name, val)
}
