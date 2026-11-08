package audit

// AuditLogger records auditing events; negative control for orders.OrderService.
type AuditLogger struct {
	LogPath string
}

// NewAuditLogger returns a new AuditLogger.
func NewAuditLogger(path string) *AuditLogger {
	return &AuditLogger{LogPath: path}
}

// ProcessOrder is a negative control: same method name but belongs to AuditLogger.
func (l *AuditLogger) ProcessOrder(orderID string) bool {
	return len(orderID) > 0
}

