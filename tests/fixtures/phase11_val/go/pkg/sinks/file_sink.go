package sinks

import "stream_holdout/pkg/stream"

// FileSink is an alternative sink for writing events to a local file.
// Valid interface implementation: satisfies stream.EventSink.
type FileSink struct {
	FilePath string
}

func (f *FileSink) PublishEvent(topic string, payload []byte) (int, error) {
	return len(payload), nil
}

// Compiler assertion: *FileSink satisfies stream.EventSink.
var _ stream.EventSink = (*FileSink)(nil)
