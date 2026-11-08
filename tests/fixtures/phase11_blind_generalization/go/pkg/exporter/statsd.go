package exporter

// StatsDExporter is an alternative valid implementation of MetricExporter.
type StatsDExporter struct {
	BaseBuffer
	Host string
}

func (s *StatsDExporter) ExportMetric(metricName string, val float64) error {
	return nil
}

// Compiler assertion: *StatsDExporter satisfies MetricExporter.
var _ MetricExporter = (*StatsDExporter)(nil)
