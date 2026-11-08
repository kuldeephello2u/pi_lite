import { DatabaseClient } from "./client.js";

/**
 * Conditional candidate: Initialized to new DatabaseClient() in constructor,
 * but reassigned in setClient method outside constructor.
 */
export class MutableClient {
  constructor() {
    this.client = new DatabaseClient("postgres://initial:5432/db");
  }

  setClient(newClient) {
    this.client = newClient;
  }

  queryMutable(queryText) {
    return this.client.executeQuery(queryText);
  }
}

