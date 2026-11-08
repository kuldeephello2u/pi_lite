package exporter

// BaseBuffer provides embedded implementation of FlushMetrics.
type BaseBuffer struct {
	Capacity int
}

func (b *BaseBuffer) FlushMetrics(ctx string) error {
	b.Capacity = 0
	return nil
}
