package audit

// AuditTrail records audit log identifiers.
// Negative control 1: Incompatible method signature (missing payload byte slice).
type AuditTrail struct {
	Records []string
}

// WriteBlock accepts only 1 parameter (id string) returning error.
// Must NOT satisfy BlockWriter or StorageEngine.
func (a *AuditTrail) WriteBlock(id string) error {
	a.Records = append(a.Records, id)
	return nil
}
