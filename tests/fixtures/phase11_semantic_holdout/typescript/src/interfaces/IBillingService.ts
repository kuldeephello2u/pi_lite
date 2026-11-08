export interface PaymentReceipt {
  receiptId: string;
  amount: number;
  status: string;
}

export interface IBillingService {
  processPayment(orderId: string, amount: number): PaymentReceipt;
}

