const { Pool } = require("pg");

const pool = new Pool({
  connectionString: "postgresql://cust_user:cust_pass@db.internal:5432/customer_db"
});

module.exports = { pool };

