package dynamic

// CandidateHelper performs unlinked dynamic invocation.
type CandidateHelper struct{}

// DynamicExport invokes ExportMetric dynamically on an untyped target.
func (c *CandidateHelper) DynamicExport(untyped any, metric string, val float64) {
	// Unlinked candidate callsite
	untyped.(interface{ ExportMetric(string, float64) error }).ExportMetric(metric, val)
}
