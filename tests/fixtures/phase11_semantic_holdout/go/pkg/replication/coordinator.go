package replication

import "docstore/pkg/engine"

// Coordinator coordinates storage operations across storage engines.
type Coordinator struct {
	Engine engine.StorageEngine
}

// Replicate writes data to the underlying StorageEngine.
// Polymorphic indirect dispatch via StorageEngine interface.
func (c *Coordinator) Replicate(id string, data []byte) error {
	return c.Engine.WriteBlock(id, data)
}
