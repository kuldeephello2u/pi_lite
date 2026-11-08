package audit

// AuditLogger writes events to audit log.
// Negative control: unrelated struct with same method name.
type AuditLogger struct {
	Prefix string
}

func (a *AuditLogger) PublishEvent(topic string, payload []byte) (int, error) {
	return len(payload), nil
}

