package audit
type AuditMetricsStore struct{}
func (a *AuditMetricsStore) ReserveStock(id string) bool { return true }
