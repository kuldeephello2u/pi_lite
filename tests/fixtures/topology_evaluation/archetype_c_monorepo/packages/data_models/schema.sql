-- Schema for monorepo data models

CREATE TABLE accounts (
    id SERIAL PRIMARY KEY,
    org_name VARCHAR(100) NOT NULL,
    api_key VARCHAR(64) NOT NULL
);

CREATE TABLE audit_logs (
    id SERIAL PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    action VARCHAR(50) NOT NULL
);

