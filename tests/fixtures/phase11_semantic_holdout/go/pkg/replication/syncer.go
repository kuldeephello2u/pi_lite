package replication

import "docstore/pkg/engine"

// Syncer syncs raw blocks using the embedded BlockWriter interface.
type Syncer struct {
	Writer engine.BlockWriter
}

// SyncBlock writes payload through the BlockWriter interface.
// Polymorphic indirect dispatch via embedded interface BlockWriter.
func (s *Syncer) SyncBlock(id string, data []byte) error {
	return s.Writer.WriteBlock(id, data)
}
