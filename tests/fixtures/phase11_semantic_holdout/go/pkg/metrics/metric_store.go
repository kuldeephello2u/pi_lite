package metrics

// MetricStore aggregates metric counts.
// Negative control 2: Incompatible method signature (different parameter types and return type).
type MetricStore struct {
	Counts map[string]int
}

// WriteBlock accepts (string, int) and returns bool instead of (string, []byte) error.
// Must NOT satisfy BlockWriter or StorageEngine.
func (m *MetricStore) WriteBlock(tag string, count int) bool {
	if m.Counts == nil {
		m.Counts = make(map[string]int)
	}
	m.Counts[tag] += count
	return true
}
