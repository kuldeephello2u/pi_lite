package metrics

// MetricCollector collects event counts.
// Negative control: unrelated struct with same method name.
type MetricCollector struct {
	Count int
}

func (m *MetricCollector) PublishEvent(topic string, payload []byte) (int, error) {
	m.Count++
	return m.Count, nil
}

