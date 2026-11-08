package engine

// BlockReader reads binary payload by document identifier.
type BlockReader interface {
	ReadBlock(id string) ([]byte, error)
}

// BlockWriter writes binary payload by document identifier.
type BlockWriter interface {
	WriteBlock(id string, data []byte) error
}

// StorageEngine embeds BlockReader and BlockWriter and adds Flush.
// Demonstrates Go interface embedding.
type StorageEngine interface {
	BlockReader
	BlockWriter
	Flush() error
}
