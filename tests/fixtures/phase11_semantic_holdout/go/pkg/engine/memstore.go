package engine

// MemoryStore is an alternative in-memory storage engine.
// Valid interface implementation: satisfies StorageEngine.
type MemoryStore struct {
	BaseStorage
	Buffer map[string][]byte
}

func NewMemoryStore() *MemoryStore {
	return &MemoryStore{
		Buffer: make(map[string][]byte),
	}
}

func (m *MemoryStore) ReadBlock(id string) ([]byte, error) {
	return m.Buffer[id], nil
}

func (m *MemoryStore) WriteBlock(id string, data []byte) error {
	m.Buffer[id] = data
	return nil
}

// Compiler assertion: *MemoryStore satisfies StorageEngine.
var _ StorageEngine = (*MemoryStore)(nil)
