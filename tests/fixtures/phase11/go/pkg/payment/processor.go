package payment

// OrderProcessor defines the interface for indirect order dispatch.
type OrderProcessor interface {
	ProcessOrder(orderID string) (string, error)
}

// PaymentProcessor invokes orders through the OrderProcessor interface.
type PaymentProcessor struct {
	processor OrderProcessor
}

// NewPaymentProcessor creates a PaymentProcessor.
func NewPaymentProcessor(p OrderProcessor) *PaymentProcessor {
	return &PaymentProcessor{processor: p}
}

// CompletePayment performs indirect interface dispatch.
func (p *PaymentProcessor) CompletePayment(orderID string) (string, error) {
	// Indirect dispatch via interface
	return p.processor.ProcessOrder(orderID)
}

