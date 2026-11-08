package sinks

// FileSink is an alternative sink for writing events to a local file.
// Negative control: must not match KafkaSink.
type FileSink struct {
	FilePath string
}

func (f *FileSink) PublishEvent(topic string, payload []byte) (int, error) {
	return len(payload), nil
}

