# Monolith Architecture Documentation

## Architecture Overview
The monolith application contains centralized routing, ORM data access, and database migrations in a single codebase.

### Modules
- `app.main`: Inbound FastAPI endpoints.
- `app.models`: SQLAlchemy models (`User`, `Product`, `Order`).
- `app.db`: PostgreSQL connection management.
- `app.services`: Business operations and database query handlers.

