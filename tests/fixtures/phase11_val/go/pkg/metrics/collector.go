package metrics

// MetricCollector collects event counts.
// Negative control: incompatible signature (name string, count int64).
// Must NOT satisfy stream.EventSink and must NOT be a direct caller.
type MetricCollector struct {
	Count int64
}

func (m *MetricCollector) PublishEvent(name string, count int64) bool {
	m.Count += count
	return true
}
