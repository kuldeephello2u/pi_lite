/**
 * Dispatcher demonstrating unconstrained function parameter calling dispatchNotification.
 * Does not import or bind EmailTransport.
 */
export function broadcastEvent(handler, eventId, eventData = {}) {
  // Unbound parameter invocation: no static guarantee that handler is EmailTransport.
  return handler.dispatchNotification(eventId, eventData);
}
