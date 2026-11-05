# Event Messaging Specifications

## Queues and Routing Keys

### `invoices.issued`
- **Exchange**: Default direct exchange
- **Producer**: `billing_service` (`services/billing_service/app/events.py`)
- **Consumer**: `ledger_service` (`services/ledger_service/src/main.rs`)
- **Payload Schema**:
  ```json
  {
    "invoice_id": 1,
    "customer_id": "cust_123",
    "amount": 199.99
  }
  ```

