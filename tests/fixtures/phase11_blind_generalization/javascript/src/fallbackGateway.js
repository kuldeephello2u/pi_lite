import { DatabaseClient } from "./client.js";

/**
 * Conditional candidate: Nullish coalescing fallback optClient ?? new DatabaseClient().
 */
export class FallbackGateway {
  constructor(optClient = null) {
    this.client = optClient ?? new DatabaseClient("postgres://fallback:5432/db");
  }

  queryFallback(queryText) {
    return this.client.executeQuery(queryText);
  }
}

