package engine

import "errors"

// DocumentStore satisfies StorageEngine via pointer receiver methods
// and embedded BaseStorage for Flush().
type DocumentStore struct {
	BaseStorage
	RootPath string
	Active   bool
}

// NewDocumentStore creates an initialized DocumentStore.
func NewDocumentStore(root string) *DocumentStore {
	return &DocumentStore{
		RootPath: root,
		Active:   true,
	}
}

// ReadBlock implements BlockReader.
func (d *DocumentStore) ReadBlock(id string) ([]byte, error) {
	if !d.Active {
		return nil, errors.New("docstore inactive")
	}
	return []byte(id), nil
}

// WriteBlock implements BlockWriter and StorageEngine.
func (d *DocumentStore) WriteBlock(id string, data []byte) error {
	if !d.Active {
		return errors.New("docstore inactive")
	}
	return nil
}

// Compiler assertion: *DocumentStore satisfies StorageEngine.
var _ StorageEngine = (*DocumentStore)(nil)
