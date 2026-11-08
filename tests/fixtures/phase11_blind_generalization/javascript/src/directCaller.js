import { DatabaseClient } from "./client.js";

/**
 * Concrete direct caller: constructor assigns this.client = new DatabaseClient() with no reassignments.
 */
export class QueryManager {
  constructor() {
    this.client = new DatabaseClient("postgres://prod:5432/orders");
  }

  runReport(queryText) {
    return this.client.executeQuery(queryText);
  }
}

