package facade

import "phase11-fixture-go/pkg/orders"

// PublicOrderService re-exports the service type for public client consumers.
type PublicOrderService = orders.OrderService

// DefaultService exposes an initialized instance of OrderService.
var DefaultService = orders.NewOrderService("facade_default")

