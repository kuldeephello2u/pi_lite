/**
 * OrderService in JavaScript.
 */
export class OrderService {
  constructor(serviceName = "js_primary_service") {
    this.serviceName = serviceName;
  }

  /**
   * Primary target method for JavaScript semantic dependency analysis.
   * @param {string} orderId 
   * @param {object} payload 
   * @returns {object}
   */
  processOrder(orderId, payload = {}) {
    return {
      status: "SUCCESS",
      orderId,
      service: this.serviceName,
      items: payload.items || 1,
    };
  }
}

