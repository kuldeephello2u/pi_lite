import { OrderService } from "@services/OrderService";
import { OrderResult } from "@interfaces/IOrderService";

export class CheckoutController {
  private orderService: OrderService;

  constructor() {
    this.orderService = new OrderService();
  }

  /**
   * Direct method invocation on OrderService instance via path alias.
   */
  public handleCheckout(orderId: string): OrderResult {
    // Direct call target
    return this.orderService.processOrder(orderId);
  }
}
