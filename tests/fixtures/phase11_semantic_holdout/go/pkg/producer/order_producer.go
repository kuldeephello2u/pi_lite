package producer

import "stream_holdout/pkg/stream"

// OrderProducer sends events directly to a KafkaSink.
type OrderProducer struct {
	Sink *stream.KafkaSink
}

// SendOrderEvent directly invokes KafkaSink.PublishEvent.
func (p *OrderProducer) SendOrderEvent(topic string, orderID string) (int, error) {
	return p.Sink.PublishEvent(topic, []byte(orderID))
}

