from pathlib import Path

from mcp_server.topology_scanner import scan_service_topology, trace_service_dependencies


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_scanner_extracts_routes_rpcs_topics_and_deployments(tmp_path: Path) -> None:
    write(
        tmp_path / "services" / "orders" / "app.py",
        '''
from fastapi import FastAPI
app = FastAPI()

@app.get("/orders")
def list_orders():
    producer.publish("orders.created", {})
''',
    )
    write(
        tmp_path / "services" / "billing" / "api.ts",
        '''
router.post("/charges", handler)
consumer.subscribe("payments.settled", handler)
''',
    )
    write(
        tmp_path / "proto" / "billing.proto",
        '''
syntax = "proto3";
service BillingService {
  rpc Charge (ChargeRequest) returns (ChargeResponse);
}
''',
    )
    write(
        tmp_path / "docker-compose.yml",
        '''
services:
  orders:
    image: orders:latest
  billing:
    image: billing:latest
''',
    )

    topo = scan_service_topology(str(tmp_path))

    assert topo["truncated"] is False
    assert "orders" in topo["services"]
    assert "billing" in topo["services"]
    assert {r["path"] for r in topo["http_routes"]} == {"/orders", "/charges"}
    assert {r["service"] for r in topo["http_routes"]} >= {"orders", "billing"}
    assert topo["proto_rpcs"][0]["service"] == "BillingService"
    assert topo["proto_rpcs"][0]["rpc"] == "Charge"
    assert {t["topic"] for t in topo["topics"]} >= {"orders.created", "payments.settled"}
    assert {d["name"] for d in topo["deployments"]} >= {"orders", "billing"}


def test_service_flow_filters_by_service_and_related_fields(tmp_path: Path) -> None:
    write(
        tmp_path / "services" / "orders" / "app.py",
        'router.get("/orders", handler)\npublish("orders.created")\n',
    )
    write(
        tmp_path / "services" / "billing" / "app.py",
        'router.get("/billing", handler)\npublish("billing.created")\n',
    )

    flow = trace_service_dependencies(str(tmp_path), "orders")

    assert all("orders" in item["service"] or "orders" in item.get("topic", "") for item in flow["http_routes"] + flow["topics"])
    assert {r["path"] for r in flow["http_routes"]} == {"/orders"}
    assert {t["topic"] for t in flow["topics"]} == {"orders.created"}


def test_topology_output_is_deterministic(tmp_path: Path) -> None:
    write(tmp_path / "services" / "b" / "app.py", 'router.get("/b", handler)\n')
    write(tmp_path / "services" / "a" / "app.py", 'router.get("/a", handler)\n')

    first = scan_service_topology(str(tmp_path))
    second = scan_service_topology(str(tmp_path))

    assert first == second
    assert [r["service"] for r in first["http_routes"]] == ["a", "b"]
