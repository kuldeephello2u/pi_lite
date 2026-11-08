import { EmailTransport } from "../transports/emailTransport.js";

/**
 * Subclass overriding dispatchNotification and calling super.dispatchNotification.
 */
export class DelegatingNotifier extends EmailTransport {
  constructor(delegatePrefix = "[DELEGATED]") {
    super("delegate@example.com");
    this.delegatePrefix = delegatePrefix;
  }

  dispatchNotification(notificationId, payload = {}) {
    const enrichedPayload = {
      ...payload,
      subject: `${this.delegatePrefix} ${payload.subject || "Notification"}`,
    };
    return super.dispatchNotification(notificationId, enrichedPayload);
  }
}
