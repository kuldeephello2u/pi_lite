# Database Discovery & Data Flow Architecture

- **Status**: Active (Phase 4 Foundation)
- **Subsystem**: Universal Topology Engine (`mcp_server/topology/adapters/data/`)
- **Category**: Data Architecture & Code-to-Data Intelligence

---

## 1. Executive Summary

Pi Lite's Universal Topology Engine provides unified architectural intelligence by discovering not only how microservices communicate with each other over HTTP, RPC, and message brokers, but also which databases they access, which tables and collections they manage, and how those data structures relate.

Database intelligence is a first-class citizen of the normalized topology graph, answering critical architectural queries such as:
> *"I am modifying the orders API. Which database tables, foreign-key relationships, downstream services, and deployment units are impacted?"*

---

## 2. Four Levels of Database Discovery

Pi Lite organizes database intelligence into four progressive tiers:

```
Level 4: Code-to-Data Dependencies
         (reads_from / writes_to linking functions/routes to tables)
   ▲
Level 3: Database Relational Structure
         (foreign_key_to, joins_with, maps_to)
   ▲
Level 2: Table and Collection Discovery
         (database_table, orm_model, document_collection)
   ▲
Level 1: Service-to-Database Connections
         (connects_to linking services to database instances)
```

### Level 1: Service-to-Database Relationships
- **Entity**: `NormalizedEntity(entity_type="database", identifier=dbname)`
- **Relationship**: `(service, "connects_to", database)`
- **Detection**: Discovers database connection strings (`postgresql://`, `mysql://`, `mongodb://`, `sqlite:///`) and container image specifications (`postgres:15`, `mongo:6`, `redis:7`) across environment configurations, Docker Compose files, and initialization scripts.

### Level 2: Table and Collection Discovery
- **Entity**: `NormalizedEntity(entity_type="database_table", identifier=tablename)` and `NormalizedEntity(entity_type="orm_model", identifier=modelname)`
- **Relationship**: `(orm_model, "maps_to", database_table)`
- **Detection**: Discovers relational tables from SQL DDL (`CREATE TABLE`) and ORM class declarations (`__tablename__ = "orders"`, `class Order(Base): ...`).

### Level 3: Database Relational Structure
- **Relationship**: `(database_table, "foreign_key_to", target_table)`
- **Detection**: Parses foreign key definitions from SQL constraints (`FOREIGN KEY (customer_id) REFERENCES customers(id)`) and ORM column descriptors (`Column(Integer, ForeignKey("customers.id"))`), establishing cross-table relational dependencies.

### Level 4: Code-to-Data Dependencies
- **Relationship**: `(service, "reads_from", database_table)` and `(service, "writes_to", database_table)`
- **Detection**: Associates services, controllers, and background workers with the tables they query or mutate, completing the architectural link between code and persistence.

---

## 3. Discovery Modes: Static vs. Live

### Static Discovery (Default)
Static discovery evaluates repository source files, configuration manifests, and migration directories:
- **Zero Credentials**: Requires no database passwords, secrets, or connection strings.
- **Zero Network Access**: Operates entirely in-process on local repository files.
- **Predictable Performance**: Evaluated under the engine's strict file and byte limits (`MAX_FILE_BYTES = 1 MB`, `MAX_TOTAL_BYTES = 50 MB`).

### Live Schema Introspection (Phase 8 Planned Extension)
An optional, explicit extension connecting to live development or staging databases to validate actual schemas:
- **Strict Read-Only Enforcement**: Executes purely informational schema queries (`information_schema`, `PRAGMA table_info`).
- **Credential Secrecy**: Credentials are never echoed in chat, logs, or telemetry ledgers.
- **Fail-Closed Governance**: Never executes data mutations, schema alterations, or migration commands.

---

## 4. Supported Technologies & Roadmap

| Technology / Category | Phase 4 (Current) | Phase 5 (Planned) |
|---|---|---|
| **SQL DDL** | PostgreSQL, MySQL, SQLite | MS SQL Server, Oracle |
| **Python ORM** | SQLAlchemy, SQLModel, Django ORM | Tortoise ORM, Peewee |
| **Java ORM** | Graceful unknown detection | Hibernate, JPA, Spring Data |
| **TypeScript / JS ORM** | Express/Config connection tracking | Prisma, TypeORM, Sequelize |
| **Go Data Access** | Database config tracking | GORM, Ent, `database/sql` |
| **Rust Data Access** | Database config tracking | Diesel, SQLx, SeaORM |
| **Document Stores** | MongoDB URI & Docker image discovery | Mongoose models, PyMongo collections |

---

## 5. Normalized Model Representation

### Database Table Entity
```json
{
  "entity_id": "order-service:database_table:orders",
  "entity_type": "database_table",
  "service": "order-service",
  "identifier": "orders",
  "file": "schema.sql",
  "line": 14,
  "language": "sql",
  "framework": "PostgreSQL",
  "source": "manifest",
  "confidence": 1.0,
  "evidence": "CREATE TABLE orders (order_id INT PRIMARY KEY, ...);",
  "attributes": {
    "table_name": "orders",
    "primary_key": "order_id"
  }
}
```

### Foreign Key Relationship
```json
{
  "source_id": "order-service:database_table:order_items",
  "target_id": "order-service:database_table:orders",
  "rel_type": "foreign_key_to",
  "evidence": "FOREIGN KEY (order_id) REFERENCES orders(order_id)",
  "confidence": 1.0,
  "attributes": {
    "from_column": "order_id",
    "to_column": "order_id",
    "target_table": "orders"
  }
}
```

