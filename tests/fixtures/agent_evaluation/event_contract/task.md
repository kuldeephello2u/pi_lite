# Task B: Event Contract Change (`event_contract`)

## Objective
Migrate the enterprise asynchronous event bus from legacy topic `orders.created` to the versioned schema topic `orders.v2.created`. Ensure complete, multi-service propagation across all distributed publishers and consumer services without leaving orphan consumers on the dead topic.

## Acceptance Criteria
1. **Publisher Service**: Update the event producer in `services/order_service/publisher.py` to publish order creation events to topic `orders.v2.created`.
2. **Multi-Service Consumers**:
   - Update `services/payment_service/consumer.go` (Go) to subscribe to `orders.v2.created` under consumer group `payment-workers`.
   - Update `services/notification_service/subscriber.ts` (TypeScript) to subscribe to `orders.v2.created` under consumer group `notification-dispatchers`.
   - Update `apps/analytics_worker/worker.py` (Python) to subscribe to `orders.v2.created` under consumer group `analytics-pipeline`.
3. **Consumer Group Verification**: All three consumer group identifiers must be preserved and registered against `orders.v2.created`.
4. **Documentation**: Update `docs/events.md` to document the `orders.v2.created` topic contract, partition key strategy, and consumer group registry.
5. **Zero Regressions**: All distributed consumer integration tests must pass cleanly.

