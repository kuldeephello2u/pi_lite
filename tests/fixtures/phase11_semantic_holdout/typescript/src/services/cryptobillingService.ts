import { IBillingService, PaymentReceipt } from "../interfaces/IBillingService";

export class CryptoBillingService implements IBillingService {
  public processPayment(orderId: string, amount: number): PaymentReceipt {
    return {
      receiptId: `CRYPTO-${orderId}`,
      amount,
      status: "CONFIRMED",
    };
  }
}

