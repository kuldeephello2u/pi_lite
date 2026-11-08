package stream

import "errors"

// EventSink defines the polymorphic contract for event dispatch.
type EventSink interface {
	PublishEvent(topic string, payload []byte) (int, error)
}

// KafkaSink implements EventSink via a pointer receiver.
type KafkaSink struct {
	Broker string
	Active bool
}

// NewKafkaSink creates a configured KafkaSink.
func NewKafkaSink(broker string) *KafkaSink {
	return &KafkaSink{
		Broker: broker,
		Active: true,
	}
}

// PublishEvent sends an event to Kafka.
func (k *KafkaSink) PublishEvent(topic string, payload []byte) (int, error) {
	if !k.Active {
		return 0, errors.New("kafka sink inactive")
	}
	return len(payload), nil
}

// Compiler assertion: *KafkaSink satisfies EventSink with pointer receiver.
var _ EventSink = (*KafkaSink)(nil)


