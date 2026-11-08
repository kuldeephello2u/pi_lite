package sinks

// IncompatibleSink has a same-name method PublishEvent but an incompatible signature:
// (1 param instead of 2, 1 return instead of 2).
// In Go, this does NOT satisfy stream.EventSink and must NOT have an implementation edge.
type IncompatibleSink struct {
	Endpoint string
}

func (i *IncompatibleSink) PublishEvent(topic string) error {
	return nil
}
