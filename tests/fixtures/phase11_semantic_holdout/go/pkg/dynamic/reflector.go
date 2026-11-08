package dynamic

// CandidateHelper invokes WriteBlock dynamically on an untyped target.
type CandidateHelper struct{}

// DynamicWrite performs an unlinked candidate invocation of WriteBlock.
func (c *CandidateHelper) DynamicWrite(untyped any, id string, data []byte) {
	// Unlinked candidate callsite
	untyped.(interface{ WriteBlock(string, []byte) error }).WriteBlock(id, data)
}
