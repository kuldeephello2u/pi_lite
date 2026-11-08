import { EmailTransport } from "../transports/emailTransport.js";

/**
 * Gateway demonstrating union fallback: optTransport || new EmailTransport().
 */
export class UnionFallbackGateway {
  constructor(optTransport = null) {
    this.transport = optTransport || new EmailTransport("fallback@example.com");
  }

  dispatchFallback(id, payload = {}) {
    return this.transport.dispatchNotification(id, payload);
  }
}
