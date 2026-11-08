package diagnostics

// RawCollector collects untyped counter metrics.
// Negative control 2: Incompatible signature: func (r *RawCollector) ExportMetric(tag string, count int) bool
type RawCollector struct {
	Total int
}

func (r *RawCollector) ExportMetric(tag string, count int) bool {
	r.Total += count
	return true
}
