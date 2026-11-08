import { BillingService } from "../services/billingService";
import { PaymentReceipt } from "../interfaces/IBillingService";

export class MutableBillingGateway {
  private billing: BillingService = new BillingService();

  public swapBilling(other: BillingService): void {
    // Mutating reassignment outside constructor
    this.billing = other;
  }

  public charge(orderId: string, amount: number): PaymentReceipt {
    return this.billing.processPayment(orderId, amount);
  }
}

