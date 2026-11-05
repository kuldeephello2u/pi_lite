# Polyglot Platform Architecture

## Overview
The Polyglot Platform orchestrates checkout, invoice generation, and financial ledger persistence
across an Express gateway proxy, Python FastAPI billing service, and Rust Axum ledger service.

## Components
- **gateway_proxy**: Edge routing and authentication.
- **billing_service**: Invoice computation and state handling.
- **ledger_service**: High-throughput transaction auditing.
- **rabbitmq**: Distributed event exchange (`invoices.issued`).

