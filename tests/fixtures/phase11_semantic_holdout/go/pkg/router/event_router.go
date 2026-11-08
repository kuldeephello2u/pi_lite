package router

import "stream_holdout/pkg/stream"

// EventRouter dispatches events polymorphically through the EventSink interface.
type EventRouter struct {
	sink stream.EventSink
}

// NewEventRouter creates an EventRouter.
func NewEventRouter(s stream.EventSink) *EventRouter {
	return &EventRouter{sink: s}
}

// RouteEvent routes an event indirectly through the interface.
func (r *EventRouter) RouteEvent(topic string, data []byte) (int, error) {
	return r.sink.PublishEvent(topic, data)
}

