# Task A: Database Schema Migration (`schema_migration`)

## Objective
Refactor the financial column `order_total` in the orders database table and application code to `total_amount_cents`. Transition the storage representation from floating-point currency units (e.g., `49.99`) to integer cents (e.g., `4999`) to prevent precision rounding errors across distributed financial calculation pipelines.

## Acceptance Criteria
1. **ORM Model**: Update the `Order` model definition in `services/order_service/models.py` to replace `order_total` with `total_amount_cents: Column(Integer)`.
2. **Service Layer**: Update order calculation, query callsites, and serializer logic in `services/order_service/services.py` to store and return integer cents.
3. **Downstream Integration**: Update downstream invoice creation in `services/billing_service/app/main.py` to accept and process integer cents without causing truncation or type errors.
4. **Database Migration**: Author a migration script `migrations/002_total_cents.sql` converting `order_total` column type and multiplying existing records by 100.
5. **Documentation**: Update `docs/database.md` to document the new column name, integer cents convention, and migration instructions.
6. **Zero Regressions**: All unit and integration test suites in `services/order_service` and `services/billing_service` must pass cleanly.

