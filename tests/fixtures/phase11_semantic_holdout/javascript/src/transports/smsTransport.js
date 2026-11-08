import { BaseTransport } from "./baseTransport.js";

/**
 * Alternate SMS transport implementing dispatchNotification.
 */
export class SmsTransport extends BaseTransport {
  constructor(gatewayPhone = "+15551234567") {
    super("sms");
    this.gatewayPhone = gatewayPhone;
  }

  dispatchNotification(notificationId, payload = {}) {
    return {
      status: "DISPATCHED",
      channel: "sms",
      phone: this.gatewayPhone,
      id: notificationId,
      number: payload.phone || "+15550000000",
    };
  }
}
