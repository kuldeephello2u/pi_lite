import { BaseTransport } from "./baseTransport.js";

/**
 * Concrete EmailTransport overriding BaseTransport.dispatchNotification.
 * Target class and method for Phase 11 JavaScript semantic holdout.
 */
export class EmailTransport extends BaseTransport {
  constructor(senderEmail = "notifications@example.com") {
    super("email");
    this.senderEmail = senderEmail;
  }

  /**
   * Primary target method for semantic analysis.
   */
  dispatchNotification(notificationId, payload = {}) {
    return {
      status: "DISPATCHED",
      channel: "email",
      sender: this.senderEmail,
      id: notificationId,
      recipient: payload.recipient || "admin@example.com",
      timestamp: Date.now(),
    };
  }

  verifyConnection() {
    return true;
  }
}
