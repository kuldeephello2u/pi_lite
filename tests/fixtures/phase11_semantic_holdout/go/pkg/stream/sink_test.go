package stream

import "testing"

func TestKafkaSink_PublishEvent(t *testing.T) {
	sink := NewKafkaSink("localhost:9092")
	n, err := sink.PublishEvent("orders", []byte("order-101"))
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if n != 9 {
		t.Fatalf("expected 9 bytes written, got %d", n)
	}
}

