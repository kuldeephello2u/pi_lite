package broadcast

import "stream_holdout/pkg/stream"

// Broadcaster sends notifications indirectly through the EventSink interface.
type Broadcaster struct {
	Sink stream.EventSink
}

// Broadcast dispatches polymorphically through the interface.
func (b *Broadcaster) Broadcast(topic string, msg []byte) (int, error) {
	return b.Sink.PublishEvent(topic, msg)
}

