import { EmailTransport } from "../transports/emailTransport.js";

/**
 * Controller demonstrating verified concrete direct calls to EmailTransport.
 */
export class AlertController {
  constructor() {
    this.emailNotifier = new EmailTransport("alerts@example.com");
  }

  /**
   * Verified concrete direct invocation on this.emailNotifier.
   */
  sendUrgentAlert(alertId, message) {
    return this.emailNotifier.dispatchNotification(alertId, {
      recipient: "oncall@example.com",
      message,
    });
  }

  /**
   * Constant bracket property invocation on instantiated EmailTransport.
   */
  sendConstantBracketAlert(alertId, message) {
    const directTransport = new EmailTransport("bracket@example.com");
    return directTransport["dispatchNotification"](alertId, {
      recipient: "ops@example.com",
      message,
    });
  }
}
