package engine

import "testing"

func TestDocumentStore_WriteBlock(t *testing.T) {
	store := NewDocumentStore("/tmp/test_docstore")
	err := store.WriteBlock("block-101", []byte("payload"))
	if err != nil {
		t.Fatalf("unexpected WriteBlock error: %v", err)
	}
}
