import { IBillingService, PaymentReceipt } from "../interfaces/IBillingService";

export class BillingService implements IBillingService {
  public processPayment(orderId: string, amount: number): PaymentReceipt {
    return {
      receiptId: `REC-${orderId}`,
      amount,
      status: "SUCCESS",
    };
  }
}

