package dynamic

// CandidateHelper invokes PublishEvent on an untyped target.
type CandidateHelper struct{}

// DynamicPublish performs an unlinked candidate invocation of PublishEvent.
func (c *CandidateHelper) DynamicPublish(untyped any, topic string, data []byte) {
	// Unlinked candidate callsite
	untyped.(interface{ PublishEvent(string, []byte) (int, error) }).PublishEvent(topic, data)
}
