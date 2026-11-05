# Event Architecture Documentation

## Topics
### `orders.created`
- **Publisher**: `order_service`
- **Consumers**:
  - `payment_service` (consumer group: `payment-workers`)
  - `notification_service` (consumer group: `notification-dispatchers`)

