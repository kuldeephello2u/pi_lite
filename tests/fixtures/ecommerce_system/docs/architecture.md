# Architecture Overview

- Order Service publishes events to `orders.created`.
- Payment Service consumes events from `orders.created`.
- Databases: PostgreSQL instance storing orders, customers, and transactions.
