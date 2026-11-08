/**
 * Base transport abstraction for notification channels.
 */
export class BaseTransport {
  constructor(channelName = "base") {
    this.channelName = channelName;
  }

  /**
   * Default dispatch implementation returning unhandled.
   */
  dispatchNotification(notificationId, payload = {}) {
    return { status: "UNHANDLED", channel: this.channelName, id: notificationId };
  }
}
