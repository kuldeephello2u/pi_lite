# Billing Service API Reference

## Endpoints

### POST /v1/invoices
Creates a new invoice record and publishes `invoices.issued` to RabbitMQ.

**Payload**:
```json
{
  "customer_id": "cust_123",
  "amount": 199.99
}
```

**Response**: `200 OK`
```json
{
  "invoice_id": 1,
  "status": "issued"
}
```

