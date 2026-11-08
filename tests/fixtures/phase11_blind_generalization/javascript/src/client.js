/**
 * Core database client defining executeQuery target method.
 */
export class DatabaseClient {
  constructor(connectionString = "default://localhost") {
    this.connectionString = connectionString;
  }

  executeQuery(query, params = {}) {
    return {
      status: "SUCCESS",
      query,
      params,
      rows: [{ id: 1, val: "sample" }],
    };
  }
}

