import { IBillingService, PaymentReceipt } from "../interfaces/IBillingService";

export class PaymentDispatcher {
  private billingHandler: IBillingService;

  constructor(billingHandler: IBillingService) {
    this.billingHandler = billingHandler;
  }

  public dispatchPayment(orderId: string, amount: number): PaymentReceipt {
    // Polymorphic interface dispatch through IBillingService
    return this.billingHandler.processPayment(orderId, amount);
  }
}

