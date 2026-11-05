# Task C: API Endpoint Deprecation (`endpoint_deprecation`)

## Objective
Deprecate the legacy unversioned HTTP endpoint `POST /api/checkout` in favor of the standardized `POST /v1/checkout` endpoint. Introduce standard RFC deprecation headers (`Sunset`, `Deprecation`) on the legacy route while ensuring external client applications and edge proxies are migrated smoothly with zero downtime.

## Acceptance Criteria
1. **Gateway Proxy Routing**: Update `services/gateway_proxy/index.js` to expose `POST /v1/checkout` as the primary route, and attach `Deprecation: true` and `Sunset: Wed, 11 Nov 2026 00:00:00 GMT` headers to legacy calls on `POST /api/checkout`.
2. **Client Callers**: Update internal client callers in `apps/customer_api/server.js` to dispatch checkout requests directly to `/v1/checkout`.
3. **Integration Mocks**: Update HTTP route mocks and integration tests in `tests/test_checkout_flow.py` to assert correct responses on `/v1/checkout`.
4. **Documentation**: Update `docs/api.md` to document the new `/v1/checkout` contract, payload parameters, and deprecation sunset timeline.
5. **Zero Regressions**: All edge proxy and client integration tests must pass cleanly.

