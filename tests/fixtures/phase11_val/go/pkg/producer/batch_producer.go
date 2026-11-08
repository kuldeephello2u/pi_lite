package producer

import "stream_holdout/pkg/stream"

// BatchProducer sends batches directly to a KafkaSink.
type BatchProducer struct {
	Sink *stream.KafkaSink
}

// FlushKafkaBatch directly invokes KafkaSink.PublishEvent.
func (b *BatchProducer) FlushKafkaBatch(topic string, batch []byte) (int, error) {
	return b.Sink.PublishEvent(topic, batch)
}

