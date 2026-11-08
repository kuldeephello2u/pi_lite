import { EmailTransport } from "../transports/emailTransport.js";
import { SmsTransport } from "../transports/smsTransport.js";

/**
 * Gateway demonstrating conditional constructor default parameter.
 * Default is new EmailTransport(), but caller can override with SmsTransport.
 */
export class NotificationGateway {
  constructor(transport = new EmailTransport()) {
    this.transport = transport;
  }

  /**
   * Method call on conditionally bound receiver this.transport.
   */
  dispatchGateway(id, payload = {}) {
    return this.transport.dispatchNotification(id, payload);
  }
}

/**
 * Caller demonstrating that the default is overridden with an alternate implementation.
 */
export function executeOverriddenGateway(id) {
  const customGateway = new NotificationGateway(new SmsTransport());
  return customGateway.dispatchGateway(id, { phone: "+15559998888" });
}
