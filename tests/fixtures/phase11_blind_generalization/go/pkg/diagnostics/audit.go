package diagnostics

// AuditLogger records diagnostic audit events.
// Negative control 1: Incompatible method signature (only accepts name string).
type AuditLogger struct {
	Entries []string
}

// ExportMetric has incompatible signature: func (a *AuditLogger) ExportMetric(name string) error
func (a *AuditLogger) ExportMetric(name string) error {
	a.Entries = append(a.Entries, name)
	return nil
}
