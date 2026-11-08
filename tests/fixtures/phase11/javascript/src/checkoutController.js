import { OrderService } from "./orderService.js";

export class CheckoutController {
  constructor() {
    this.orderService = new OrderService();
  }

  /**
   * Direct method invocation on OrderService.processOrder.
   */
  handleCheckout(orderId, items = []) {
    // Direct call target
    return this.orderService.processOrder(orderId, { items });
  }
}

