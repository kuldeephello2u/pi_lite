package client

import "docstore/pkg/engine"

// BackupAgent writes snapshots directly to a DocumentStore instance.
type BackupAgent struct {
	Store *engine.DocumentStore
}

// BackupSnapshot directly calls DocumentStore.WriteBlock.
func (b *BackupAgent) BackupSnapshot(snapshotID string, bytes []byte) error {
	return b.Store.WriteBlock(snapshotID, bytes)
}
