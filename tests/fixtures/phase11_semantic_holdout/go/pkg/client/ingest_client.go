package client

import "docstore/pkg/engine"

// IngestClient writes documents directly to a DocumentStore instance.
type IngestClient struct {
	Store *engine.DocumentStore
}

// IngestDocument directly calls DocumentStore.WriteBlock.
func (c *IngestClient) IngestDocument(docID string, payload []byte) error {
	return c.Store.WriteBlock(docID, payload)
}
