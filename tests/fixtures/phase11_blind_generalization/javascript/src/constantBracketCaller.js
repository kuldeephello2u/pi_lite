import { DatabaseClient } from "./client.js";

/**
 * Constant bracket caller: client["executeQuery"](q) on instantiated DatabaseClient.
 */
export function executeConstantBracket(queryText) {
  const directClient = new DatabaseClient("postgres://reporting:5432/analytics");
  return directClient["executeQuery"](queryText);
}

