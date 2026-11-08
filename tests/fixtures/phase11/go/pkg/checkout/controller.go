package checkout

import (
	"phase11-fixture-go/pkg/orders"
)

// CheckoutController directly invokes OrderService.ProcessOrder.
type CheckoutController struct {
	OrderService *orders.OrderService
}

// NewCheckoutController creates a new CheckoutController.
func NewCheckoutController(svc *orders.OrderService) *CheckoutController {
	return &CheckoutController{OrderService: svc}
}

// HandleCheckout processes the checkout request by directly calling ProcessOrder.
func (c *CheckoutController) HandleCheckout(orderID string) (string, error) {
	// Direct call to orders.OrderService.ProcessOrder
	return c.OrderService.ProcessOrder(orderID)
}

