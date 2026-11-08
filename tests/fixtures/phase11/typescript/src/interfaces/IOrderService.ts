export interface OrderResult {
  status: string;
  orderId: string;
  processedAt: string;
}

export interface IOrderService {
  processOrder(orderId: string, payload?: Record<string, unknown>): OrderResult;
}

