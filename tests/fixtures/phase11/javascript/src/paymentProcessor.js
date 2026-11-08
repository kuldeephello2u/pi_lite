export class PaymentProcessor {
  constructor(orderHandler) {
    this.orderHandler = orderHandler;
  }

  /**
   * Indirect polymorphic dispatch through handler parameter.
   */
  completePayment(orderId, paymentDetails) {
    return this.orderHandler.processOrder(orderId, paymentDetails);
  }
}

