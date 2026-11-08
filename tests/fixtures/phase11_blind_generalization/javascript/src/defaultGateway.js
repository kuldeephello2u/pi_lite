import { DatabaseClient } from "./client.js";

/**
 * Conditional candidate: Constructor parameter default client = new DatabaseClient().
 * Callers can override with an alternate client implementation.
 */
export class DefaultGateway {
  constructor(client = new DatabaseClient()) {
    this.client = client;
  }

  queryGateway(queryText) {
    return this.client.executeQuery(queryText);
  }
}

