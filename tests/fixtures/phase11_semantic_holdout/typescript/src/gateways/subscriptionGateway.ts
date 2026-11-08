import { BillingService } from "../services/billingService";
import { CryptoBillingService } from "../services/cryptobillingService";
import { PaymentReceipt } from "../interfaces/IBillingService";

export class SubscriptionGateway {
  constructor(public billing: BillingService = new BillingService()) {}

  public renewSubscription(subId: string, fee: number): PaymentReceipt {
    return this.billing.processPayment(subId, fee);
  }
}

export function runOverriddenRenewal(subId: string): PaymentReceipt {
  // Overriding argument passed to constructor default
  const customGateway = new SubscriptionGateway(new CryptoBillingService() as any);
  return customGateway.renewSubscription(subId, 99.0);
}

