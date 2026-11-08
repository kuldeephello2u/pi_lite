package audit

// AuditLogger writes events to audit log.
// Negative control: incompatible signature (entry string) error.
// Must NOT satisfy stream.EventSink and must NOT be a direct caller.
type AuditLogger struct {
	Prefix string
}

func (a *AuditLogger) PublishEvent(entry string) error {
	return nil
}
