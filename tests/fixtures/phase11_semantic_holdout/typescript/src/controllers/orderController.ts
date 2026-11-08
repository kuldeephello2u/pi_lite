import { BillingService } from "../services/billingService";
import { PaymentReceipt } from "../interfaces/IBillingService";

export class OrderController {
  private billing: BillingService;

  constructor() {
    this.billing = new BillingService();
  }

  public checkout(orderId: string, amount: number): PaymentReceipt {
    // Direct concrete method invocation
    return this.billing.processPayment(orderId, amount);
  }
}

