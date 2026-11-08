/**
 * Negative control: Unconstrained function parameter client.executeQuery.
 * Has no static guarantee or binding to DatabaseClient.
 */
export function broadcastQuery(handler, queryText) {
  return handler.executeQuery(queryText);
}

