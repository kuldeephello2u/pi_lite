package engine

// BaseStorage provides default Flush implementation for embedded structs.
type BaseStorage struct {
	SyncCount int
}

func (b *BaseStorage) Flush() error {
	b.SyncCount++
	return nil
}
