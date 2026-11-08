import { IOrderService, OrderResult } from "@interfaces/IOrderService";

export class PaymentProcessor {
  private handler: IOrderService;

  constructor(handler: IOrderService) {
    this.handler = handler;
  }

  /**
   * Indirect interface dispatch via IOrderService.
   */
  public completePayment(orderId: string): OrderResult {
    return this.handler.processOrder(orderId);
  }
}

