#!/usr/bin/env python3
"""build_phase11_transfer_fixtures.py: Generates canonical independent holdout fixtures and manifests for all 11 Phase 11 ecosystems.

Holdout fixtures use completely distinct domain entities (InventoryService.reserve_stock / reserveStock),
different package topologies, and separate negative controls (AuditMetricsStore.reserve_stock)
to eliminate benchmark overfitting during adapter development.
"""
from __future__ import annotations

import json
from pathlib import Path

PI_LITE_ROOT = Path("/home/kuldeep/Desktop/code/pi_lite")
HOLDOUT_FIXTURE_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11_transfer"
HOLDOUT_MANIFEST_ROOT = PI_LITE_ROOT / "docs" / "architecture" / "phase11" / "manifests_transfer"


def create_all_holdouts():
    HOLDOUT_FIXTURE_ROOT.mkdir(parents=True, exist_ok=True)
    HOLDOUT_MANIFEST_ROOT.mkdir(parents=True, exist_ok=True)

    # 1. Python
    py = HOLDOUT_FIXTURE_ROOT / "python"
    (py / "src").mkdir(parents=True, exist_ok=True)
    (py / "tests").mkdir(parents=True, exist_ok=True)
    (py / "pyproject.toml").write_text('[project]\nname = "phase11-holdout-python"\nversion = "0.1.0"\n')
    (py / "src" / "inventory_service.py").write_text("""class InventoryService:
    def reserve_stock(self, sku: str, quantity: int) -> dict:
        return {"status": "RESERVED", "sku": sku, "quantity": quantity}
""")
    (py / "src" / "warehouse_dispatcher.py").write_text("""from .inventory_service import InventoryService
class WarehouseDispatcher:
    def __init__(self, svc: InventoryService | None = None): self.svc = svc or InventoryService()
    def allocate_items(self, sku: str, qty: int): return self.svc.reserve_stock(sku, qty)
""")
    (py / "src" / "stock_allocator.py").write_text("""from typing import Protocol
class IReceiver(Protocol):
    def reserve_stock(self, sku: str, quantity: int) -> dict: ...
class StockAllocator:
    def __init__(self, r: IReceiver): self.r = r
    def dispatch(self, sku: str, qty: int): return self.r.reserve_stock(sku, qty)
""")
    (py / "src" / "__init__.py").write_text("from .inventory_service import InventoryService\n__all__ = ['InventoryService']\n")
    (py / "src" / "audit_metrics.py").write_text("class AuditMetricsStore:\n    def reserve_stock(self, m_id: str): return True\n")
    (py / "src" / "dynamic_stock_dispatcher.py").write_text("class DynamicDispatcher:\n    def invoke(self, target, sku, qty): return getattr(target, 'reserve_stock')(sku, qty)\n")
    (py / "tests" / "test_inventory_service.py").write_text("""from src.inventory_service import InventoryService
def test_reserve(): assert InventoryService().reserve_stock("SKU-1", 1)["status"] == "RESERVED"
""")
    _write_manifest("python", "src/inventory_service.py", "reserve_stock", "InventoryService", [
        ("src/inventory_service.py", "reserve_stock", "DEFINES_TARGET", "defines", False, False, False, False, False, False, False, False),
        ("src/warehouse_dispatcher.py", "allocate_items", "CALLS_DIRECT", "calls", True, False, False, False, False, False, True, True),
        ("src/stock_allocator.py", "dispatch", "DISPATCHES_INDIRECT", "dispatches_indirect", False, True, False, False, False, False, True, True),
        ("src/__init__.py", None, "EXPOSES_PACKAGE", "exposes_package", False, False, False, True, False, False, True, True),
        ("src/audit_metrics.py", "reserve_stock", "NEGATIVE_CONTROL", "none", False, False, False, False, True, False, False, False),
        ("src/dynamic_stock_dispatcher.py", "invoke", "HEURISTIC_CANDIDATE", "connects_to", False, False, False, False, False, True, False, True),
        ("tests/test_inventory_service.py", "test_reserve", "COVERS_TEST", "covers_test", True, False, True, False, False, False, True, True),
    ])

    # 2. Rust
    rs = HOLDOUT_FIXTURE_ROOT / "rust"
    (rs / "src").mkdir(parents=True, exist_ok=True)
    (rs / "tests").mkdir(parents=True, exist_ok=True)
    (rs / "Cargo.toml").write_text('[package]\nname = "phase11-holdout-rust"\nversion = "0.1.0"\nedition = "2021"\n')
    (rs / "src" / "inventory_service.rs").write_text("""pub struct InventoryService;
impl InventoryService {
    pub fn reserve_stock(&self, sku: &str, qty: u32) -> String { format!("{}:{}", sku, qty) }
}
""")
    (rs / "src" / "warehouse_dispatcher.rs").write_text("""use crate::inventory_service::InventoryService;
pub struct WarehouseDispatcher { svc: InventoryService }
impl WarehouseDispatcher {
    pub fn new(svc: InventoryService) -> Self { Self { svc } }
    pub fn allocate_items(&self, sku: &str, qty: u32) -> String { self.svc.reserve_stock(sku, qty) }
}
""")
    (rs / "src" / "stock_allocator.rs").write_text("""pub trait InventoryReceiver { fn reserve_stock(&self, sku: &str, qty: u32) -> String; }
use crate::inventory_service::InventoryService;
impl InventoryReceiver for InventoryService {
    fn reserve_stock(&self, sku: &str, qty: u32) -> String { self.reserve_stock(sku, qty) }
}
pub struct StockAllocator { r: Box<dyn InventoryReceiver> }
impl StockAllocator {
    pub fn new(r: Box<dyn InventoryReceiver>) -> Self { Self { r } }
    pub fn dispatch(&self, sku: &str, qty: u32) -> String { self.r.reserve_stock(sku, qty) }
}
""")
    (rs / "src" / "lib.rs").write_text("""pub mod inventory_service;
pub mod warehouse_dispatcher;
pub mod stock_allocator;
pub mod audit_metrics;
pub mod dynamic_stock_dispatcher;
pub use inventory_service::InventoryService;
""")
    (rs / "src" / "audit_metrics.rs").write_text("pub struct AuditMetricsStore;\nimpl AuditMetricsStore { pub fn reserve_stock(&self, _id: &str) -> bool { true } }\n")
    (rs / "src" / "dynamic_stock_dispatcher.rs").write_text("pub struct DynamicDispatcher;\n")
    (rs / "tests" / "test_inventory_service.rs").write_text("""use phase11_transfer_rust::inventory_service::InventoryService;
#[test] fn test_reserve() { assert_eq!(InventoryService.reserve_stock("A", 1), "A:1"); }
""")
    _write_manifest("rust", "src/inventory_service.rs", "reserve_stock", "InventoryService", [
        ("src/inventory_service.rs", "reserve_stock", "DEFINES_TARGET", "defines", False, False, False, False, False, False, False, False),
        ("src/warehouse_dispatcher.rs", "allocate_items", "CALLS_DIRECT", "calls", True, False, False, False, False, False, True, True),
        ("src/stock_allocator.rs", "dispatch", "DISPATCHES_INDIRECT", "dispatches_indirect", False, True, False, False, False, False, True, True),
        ("src/lib.rs", None, "EXPOSES_PACKAGE", "exposes_package", False, False, False, True, False, False, True, True),
        ("src/audit_metrics.rs", "reserve_stock", "NEGATIVE_CONTROL", "none", False, False, False, False, True, False, False, False),
        ("src/dynamic_stock_dispatcher.rs", None, "HEURISTIC_CANDIDATE", "connects_to", False, False, False, False, False, True, False, True),
        ("tests/test_inventory_service.rs", "test_reserve", "COVERS_TEST", "covers_test", True, False, True, False, False, False, True, True),
    ])

    # 3. Go
    go_dir = HOLDOUT_FIXTURE_ROOT / "go"
    (go_dir / "pkg" / "inventory").mkdir(parents=True, exist_ok=True)
    (go_dir / "pkg" / "warehouse").mkdir(parents=True, exist_ok=True)
    (go_dir / "pkg" / "allocator").mkdir(parents=True, exist_ok=True)
    (go_dir / "pkg" / "audit").mkdir(parents=True, exist_ok=True)
    (go_dir / "pkg" / "dynamic").mkdir(parents=True, exist_ok=True)
    (go_dir / "go.mod").write_text("module phase11-holdout-go\n\ngo 1.21\n")
    (go_dir / "pkg" / "inventory" / "service.go").write_text("""package inventory
type InventoryService struct{}
func (s *InventoryService) ReserveStock(sku string, qty int) string { return sku }
""")
    (go_dir / "pkg" / "warehouse" / "dispatcher.go").write_text("""package warehouse
import "phase11-holdout-go/pkg/inventory"
type WarehouseDispatcher struct { Svc *inventory.InventoryService }
func (w *WarehouseDispatcher) AllocateItems(sku string, qty int) string { return w.Svc.ReserveStock(sku, qty) }
""")
    (go_dir / "pkg" / "allocator" / "allocator.go").write_text("""package allocator
type Receiver interface { ReserveStock(sku string, qty int) string }
type StockAllocator struct { R Receiver }
func (a *StockAllocator) Dispatch(sku string, qty int) string { return a.R.ReserveStock(sku, qty) }
""")
    (go_dir / "pkg" / "inventory" / "facade.go").write_text("""package inventory
type PublicInventoryService = InventoryService
""")
    (go_dir / "pkg" / "audit" / "metrics.go").write_text("""package audit
type AuditMetricsStore struct{}
func (a *AuditMetricsStore) ReserveStock(id string) bool { return true }
""")
    (go_dir / "pkg" / "dynamic" / "dispatch.go").write_text("package dynamic\n")
    (go_dir / "pkg" / "inventory" / "service_test.go").write_text("""package inventory
import "testing"
func TestReserveStock(t *testing.T) {
    s := &InventoryService{}
    if s.ReserveStock("X", 1) != "X" { t.Fail() }
}
""")
    _write_manifest("go", "pkg/inventory/service.go", "ReserveStock", "InventoryService", [
        ("pkg/inventory/service.go", "ReserveStock", "DEFINES_TARGET", "defines", False, False, False, False, False, False, False, False),
        ("pkg/warehouse/dispatcher.go", "AllocateItems", "CALLS_DIRECT", "calls", True, False, False, False, False, False, True, True),
        ("pkg/allocator/allocator.go", "Dispatch", "DISPATCHES_INDIRECT", "dispatches_indirect", False, True, False, False, False, False, True, True),
        ("pkg/inventory/facade.go", None, "EXPOSES_PACKAGE", "exposes_package", False, False, False, True, False, False, True, True),
        ("pkg/audit/metrics.go", "ReserveStock", "NEGATIVE_CONTROL", "none", False, False, False, False, True, False, False, False),
        ("pkg/dynamic/dispatch.go", None, "HEURISTIC_CANDIDATE", "connects_to", False, False, False, False, False, True, False, True),
        ("pkg/inventory/service_test.go", "TestReserveStock", "COVERS_TEST", "covers_test", True, False, True, False, False, False, True, True),
    ])

    # 4. JavaScript
    js = HOLDOUT_FIXTURE_ROOT / "javascript"
    (js / "src").mkdir(parents=True, exist_ok=True)
    (js / "test").mkdir(parents=True, exist_ok=True)
    (js / "package.json").write_text('{"name": "phase11-holdout-js", "version": "1.0.0", "type": "module"}\n')
    (js / "src" / "inventoryService.js").write_text("""export class InventoryService {
  reserveStock(sku, qty) { return { status: "RESERVED", sku, qty }; }
}
""")
    (js / "src" / "warehouseDispatcher.js").write_text("""import { InventoryService } from "./inventoryService.js";
export class WarehouseDispatcher {
  constructor(svc = new InventoryService()) { this.svc = svc; }
  allocateItems(sku, qty) { return this.svc.reserveStock(sku, qty); }
}
""")
    (js / "src" / "stockAllocator.js").write_text("""export class StockAllocator {
  constructor(r) { this.r = r; }
  dispatch(sku, qty) { return this.r.reserveStock(sku, qty); }
}
""")
    (js / "src" / "index.js").write_text('export { InventoryService } from "./inventoryService.js";\n')
    (js / "src" / "auditMetrics.js").write_text("export class AuditMetricsStore { reserveStock(id) { return true; } }\n")
    (js / "src" / "dynamicStockDispatcher.js").write_text("export class DynamicDispatcher {}\n")
    (js / "test" / "inventoryService.test.js").write_text("""import test from "node:test";
import assert from "node:assert/strict";
import { InventoryService } from "../src/inventoryService.js";
test("reserve", () => { assert.equal(new InventoryService().reserveStock("A", 1).sku, "A"); });
""")
    _write_manifest("javascript", "src/inventoryService.js", "reserveStock", "InventoryService", [
        ("src/inventoryService.js", "reserveStock", "DEFINES_TARGET", "defines", False, False, False, False, False, False, False, False),
        ("src/warehouseDispatcher.js", "allocateItems", "CALLS_DIRECT", "calls", True, False, False, False, False, False, True, True),
        ("src/stockAllocator.js", "dispatch", "DISPATCHES_INDIRECT", "dispatches_indirect", False, True, False, False, False, False, True, True),
        ("src/index.js", None, "EXPOSES_PACKAGE", "exposes_package", False, False, False, True, False, False, True, True),
        ("src/auditMetrics.js", "reserveStock", "NEGATIVE_CONTROL", "none", False, False, False, False, True, False, False, False),
        ("src/dynamicStockDispatcher.js", None, "HEURISTIC_CANDIDATE", "connects_to", False, False, False, False, False, True, False, True),
        ("test/inventoryService.test.js", None, "COVERS_TEST", "covers_test", True, False, True, False, False, False, True, True),
    ])

    # 5. TypeScript
    ts = HOLDOUT_FIXTURE_ROOT / "typescript"
    (ts / "src" / "services").mkdir(parents=True, exist_ok=True)
    (ts / "test").mkdir(parents=True, exist_ok=True)
    (ts / "package.json").write_text('{"name": "phase11-holdout-ts", "version": "1.0.0"}\n')
    (ts / "tsconfig.json").write_text("""{
  "compilerOptions": { "target": "ES2022", "module": "CommonJS", "strict": true },
  "include": ["src/**/*", "test/**/*"]
}
""")
    (ts / "src" / "services" / "InventoryService.ts").write_text("""export interface IInventoryService {
  reserveStock(sku: string, qty: number): boolean;
}
export class InventoryService implements IInventoryService {
  public reserveStock(sku: string, qty: number): boolean { return qty > 0; }
}
""")
    (ts / "src" / "WarehouseDispatcher.ts").write_text("""import { InventoryService } from "./services/InventoryService";
export class WarehouseDispatcher {
  constructor(private svc: InventoryService = new InventoryService()) {}
  public allocateItems(sku: string, qty: number): boolean { return this.svc.reserveStock(sku, qty); }
}
""")
    (ts / "src" / "StockAllocator.ts").write_text("""import { IInventoryService } from "./services/InventoryService";
export class StockAllocator {
  constructor(private r: IInventoryService) {}
  public dispatch(sku: string, qty: number): boolean { return this.r.reserveStock(sku, qty); }
}
""")
    (ts / "src" / "index.ts").write_text('export { InventoryService } from "./services/InventoryService";\n')
    (ts / "src" / "AuditMetrics.ts").write_text("export class AuditMetricsStore { public reserveStock(id: string): boolean { return true; } }\n")
    (ts / "src" / "DynamicStockDispatcher.ts").write_text("export class DynamicDispatcher {}\n")
    (ts / "test" / "InventoryService.test.ts").write_text("""import { InventoryService } from "../src/services/InventoryService";
declare function test(n: string, fn: () => void): void;
test("holdout", () => { new InventoryService().reserveStock("A", 1); });
""")
    _write_manifest("typescript", "src/services/InventoryService.ts", "reserveStock", "InventoryService", [
        ("src/services/InventoryService.ts", "reserveStock", "DEFINES_TARGET", "defines", False, False, False, False, False, False, False, False),
        ("src/WarehouseDispatcher.ts", "allocateItems", "CALLS_DIRECT", "calls", True, False, False, False, False, False, True, True),
        ("src/StockAllocator.ts", "dispatch", "DISPATCHES_INDIRECT", "dispatches_indirect", False, True, False, False, False, False, True, True),
        ("src/index.ts", None, "EXPOSES_PACKAGE", "exposes_package", False, False, False, True, False, False, True, True),
        ("src/AuditMetrics.ts", "reserveStock", "NEGATIVE_CONTROL", "none", False, False, False, False, True, False, False, False),
        ("src/DynamicStockDispatcher.ts", None, "HEURISTIC_CANDIDATE", "connects_to", False, False, False, False, False, True, False, True),
        ("test/InventoryService.test.ts", None, "COVERS_TEST", "covers_test", True, False, True, False, False, False, True, True),
    ])

    # 6. Java
    jv = HOLDOUT_FIXTURE_ROOT / "java"
    (jv / "src" / "main" / "java" / "com" / "example" / "inventory").mkdir(parents=True, exist_ok=True)
    (jv / "src" / "main" / "java" / "com" / "example" / "audit").mkdir(parents=True, exist_ok=True)
    (jv / "src" / "test" / "java" / "com" / "example" / "inventory").mkdir(parents=True, exist_ok=True)
    (jv / "pom.xml").write_text('<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>phase11-holdout-java</artifactId><version>0.1.0</version></project>\n')
    (jv / "src" / "main" / "java" / "com" / "example" / "inventory" / "InventoryService.java").write_text("""package com.example.inventory;
public class InventoryService {
    public boolean reserveStock(String sku, int qty) { return qty > 0; }
}
""")
    (jv / "src" / "main" / "java" / "com" / "example" / "inventory" / "WarehouseDispatcher.java").write_text("""package com.example.inventory;
public class WarehouseDispatcher {
    private final InventoryService svc = new InventoryService();
    public boolean allocateItems(String sku, int qty) { return svc.reserveStock(sku, qty); }
}
""")
    (jv / "src" / "main" / "java" / "com" / "example" / "inventory" / "StockAllocator.java").write_text("""package com.example.inventory;
interface IReceiver { boolean reserveStock(String sku, int qty); }
public class StockAllocator {
    private final IReceiver r;
    public StockAllocator(IReceiver r) { this.r = r; }
    public boolean dispatch(String sku, int qty) { return r.reserveStock(sku, qty); }
}
""")
    (jv / "src" / "main" / "java" / "com" / "example" / "inventory" / "InventoryFacade.java").write_text("""package com.example.inventory;
public class InventoryFacade {
    public static final InventoryService instance = new InventoryService();
}
""")
    (jv / "src" / "main" / "java" / "com" / "example" / "audit" / "AuditMetrics.java").write_text("""package com.example.audit;
public class AuditMetrics {
    public boolean reserveStock(String id) { return true; }
}
""")
    (jv / "src" / "main" / "java" / "com" / "example" / "inventory" / "DynamicDispatcher.java").write_text("""package com.example.inventory;
public class DynamicDispatcher {}
""")
    (jv / "src" / "test" / "java" / "com" / "example" / "inventory" / "InventoryTest.java").write_text("""package com.example.inventory;
public class InventoryTest {
    public void testReserve() { assert new InventoryService().reserveStock("A", 1); }
}
""")
    _write_manifest("java", "src/main/java/com/example/inventory/InventoryService.java", "reserveStock", "InventoryService", [
        ("src/main/java/com/example/inventory/InventoryService.java", "reserveStock", "DEFINES_TARGET", "defines", False, False, False, False, False, False, False, False),
        ("src/main/java/com/example/inventory/WarehouseDispatcher.java", "allocateItems", "CALLS_DIRECT", "calls", True, False, False, False, False, False, True, True),
        ("src/main/java/com/example/inventory/StockAllocator.java", "dispatch", "DISPATCHES_INDIRECT", "dispatches_indirect", False, True, False, False, False, False, True, True),
        ("src/main/java/com/example/inventory/InventoryFacade.java", None, "EXPOSES_PACKAGE", "exposes_package", False, False, False, True, False, False, True, True),
        ("src/main/java/com/example/audit/AuditMetrics.java", "reserveStock", "NEGATIVE_CONTROL", "none", False, False, False, False, True, False, False, False),
        ("src/main/java/com/example/inventory/DynamicDispatcher.java", None, "HEURISTIC_CANDIDATE", "connects_to", False, False, False, False, False, True, False, True),
        ("src/test/java/com/example/inventory/InventoryTest.java", "testReserve", "COVERS_TEST", "covers_test", True, False, True, False, False, False, True, True),
    ])

    # 7. PHP
    php_dir = HOLDOUT_FIXTURE_ROOT / "php"
    (php_dir / "src").mkdir(parents=True, exist_ok=True)
    (php_dir / "tests").mkdir(parents=True, exist_ok=True)
    (php_dir / "composer.json").write_text('{"name": "example/phase11-holdout-php"}\n')
    (php_dir / "src" / "InventoryService.php").write_text("""<?php
namespace App;
class InventoryService { public function reserveStock(string $sku, int $qty): bool { return $qty > 0; } }
""")
    (php_dir / "src" / "WarehouseDispatcher.php").write_text("""<?php
namespace App;
class WarehouseDispatcher {
    public function allocateItems(string $sku, int $qty): bool { return (new InventoryService())->reserveStock($sku, $qty); }
}
""")
    (php_dir / "src" / "StockAllocator.php").write_text("""<?php
namespace App;
interface IReceiver { public function reserveStock(string $sku, int $qty): bool; }
class StockAllocator {
    private IReceiver $r;
    public function __construct(IReceiver $r) { $this->r = $r; }
    public function dispatch(string $sku, int $qty): bool { return $this->r->reserveStock($sku, $qty); }
}
""")
    (php_dir / "src" / "InventoryFacade.php").write_text("<?php\nnamespace App;\nclass InventoryFacade { public static function get(): InventoryService { return new InventoryService(); } }\n")
    (php_dir / "src" / "AuditMetrics.php").write_text("<?php\nnamespace Audit;\nclass AuditMetrics { public function reserveStock(string $id): bool { return true; } }\n")
    (php_dir / "src" / "DynamicDispatcher.php").write_text("<?php\nnamespace App;\nclass DynamicDispatcher {}\n")
    (php_dir / "tests" / "InventoryTest.php").write_text("""<?php
namespace Tests;
use App\InventoryService;
class InventoryTest { public function testReserve() { assert((new InventoryService())->reserveStock('A', 1)); } }
""")
    _write_manifest("php", "src/InventoryService.php", "reserveStock", "InventoryService", [
        ("src/InventoryService.php", "reserveStock", "DEFINES_TARGET", "defines", False, False, False, False, False, False, False, False),
        ("src/WarehouseDispatcher.php", "allocateItems", "CALLS_DIRECT", "calls", True, False, False, False, False, False, True, True),
        ("src/StockAllocator.php", "dispatch", "DISPATCHES_INDIRECT", "dispatches_indirect", False, True, False, False, False, False, True, True),
        ("src/InventoryFacade.php", None, "EXPOSES_PACKAGE", "exposes_package", False, False, False, True, False, False, True, True),
        ("src/AuditMetrics.php", "reserveStock", "NEGATIVE_CONTROL", "none", False, False, False, False, True, False, False, False),
        ("src/DynamicDispatcher.php", None, "HEURISTIC_CANDIDATE", "connects_to", False, False, False, False, False, True, False, True),
        ("tests/InventoryTest.php", "testReserve", "COVERS_TEST", "covers_test", True, False, True, False, False, False, True, True),
    ])

    # 8. Dart / Flutter
    dart_dir = HOLDOUT_FIXTURE_ROOT / "dart_flutter"
    (dart_dir / "lib" / "src").mkdir(parents=True, exist_ok=True)
    (dart_dir / "test").mkdir(parents=True, exist_ok=True)
    (dart_dir / "pubspec.yaml").write_text("name: phase11_transfer_dart\nenvironment:\n  sdk: '>=3.0.0 <4.0.0'\n")
    (dart_dir / "lib" / "src" / "inventory_service.dart").write_text("""class InventoryService {
  bool reserveStock(String sku, int qty) => qty > 0;
}
""")
    (dart_dir / "lib" / "src" / "warehouse_dispatcher.dart").write_text("""import 'inventory_service.dart';
class WarehouseDispatcher {
  final InventoryService svc = InventoryService();
  bool allocateItems(String sku, int qty) => svc.reserveStock(sku, qty);
}
""")
    (dart_dir / "lib" / "src" / "stock_allocator.dart").write_text("""abstract class IReceiver { bool reserveStock(String sku, int qty); }
class StockAllocator {
  final IReceiver r;
  StockAllocator(this.r);
  bool dispatch(String sku, int qty) => r.reserveStock(sku, qty);
}
""")
    (dart_dir / "lib" / "inventory.dart").write_text("export 'src/inventory_service.dart';\n")
    (dart_dir / "lib" / "src" / "audit_metrics.dart").write_text("class AuditMetrics { bool reserveStock(String id) => true; }\n")
    (dart_dir / "lib" / "src" / "dynamic_dispatcher.dart").write_text("class DynamicDispatcher {}\n")
    (dart_dir / "test" / "inventory_test.dart").write_text("""import '../lib/src/inventory_service.dart';
void main() { assert(InventoryService().reserveStock('A', 1)); }
""")
    _write_manifest("dart", "lib/src/inventory_service.dart", "reserveStock", "InventoryService", [
        ("lib/src/inventory_service.dart", "reserveStock", "DEFINES_TARGET", "defines", False, False, False, False, False, False, False, False),
        ("lib/src/warehouse_dispatcher.dart", "allocateItems", "CALLS_DIRECT", "calls", True, False, False, False, False, False, True, True),
        ("lib/src/stock_allocator.dart", "dispatch", "DISPATCHES_INDIRECT", "dispatches_indirect", False, True, False, False, False, False, True, True),
        ("lib/inventory.dart", None, "EXPOSES_PACKAGE", "exposes_package", False, False, False, True, False, False, True, True),
        ("lib/src/audit_metrics.dart", "reserveStock", "NEGATIVE_CONTROL", "none", False, False, False, False, True, False, False, False),
        ("lib/src/dynamic_dispatcher.dart", None, "HEURISTIC_CANDIDATE", "connects_to", False, False, False, False, False, True, False, True),
        ("test/inventory_test.dart", "main", "COVERS_TEST", "covers_test", True, False, True, False, False, False, True, True),
    ])

    # 9. Kotlin
    kt_dir = HOLDOUT_FIXTURE_ROOT / "kotlin"
    (kt_dir / "src" / "main" / "kotlin" / "com" / "example" / "inventory").mkdir(parents=True, exist_ok=True)
    (kt_dir / "src" / "main" / "kotlin" / "com" / "example" / "audit").mkdir(parents=True, exist_ok=True)
    (kt_dir / "src" / "test" / "kotlin" / "com" / "example" / "inventory").mkdir(parents=True, exist_ok=True)
    (kt_dir / "build.gradle.kts").write_text('plugins { kotlin("jvm") version "1.9.22" }\n')
    (kt_dir / "src" / "main" / "kotlin" / "com" / "example" / "inventory" / "InventoryService.kt").write_text("""package com.example.inventory
class InventoryService { fun reserveStock(sku: String, qty: Int): Boolean = qty > 0 }
""")
    (kt_dir / "src" / "main" / "kotlin" / "com" / "example" / "inventory" / "WarehouseDispatcher.kt").write_text("""package com.example.inventory
class WarehouseDispatcher(private val svc: InventoryService = InventoryService()) {
    fun allocateItems(sku: String, qty: Int): Boolean = svc.reserveStock(sku, qty)
}
""")
    (kt_dir / "src" / "main" / "kotlin" / "com" / "example" / "inventory" / "StockAllocator.kt").write_text("""package com.example.inventory
interface IReceiver { fun reserveStock(sku: String, qty: Int): Boolean }
class StockAllocator(private val r: IReceiver) {
    fun dispatch(sku: String, qty: Int): Boolean = r.reserveStock(sku, qty)
}
""")
    (kt_dir / "src" / "main" / "kotlin" / "com" / "example" / "inventory" / "InventoryFacade.kt").write_text("package com.example.inventory\nobject InventoryFacade { val instance = InventoryService() }\n")
    (kt_dir / "src" / "main" / "kotlin" / "com" / "example" / "audit" / "AuditMetrics.kt").write_text("package com.example.audit\nclass AuditMetrics { fun reserveStock(id: String): Boolean = true }\n")
    (kt_dir / "src" / "main" / "kotlin" / "com" / "example" / "inventory" / "DynamicDispatcher.kt").write_text("package com.example.inventory\nclass DynamicDispatcher\n")
    (kt_dir / "src" / "test" / "kotlin" / "com" / "example" / "inventory" / "InventoryTest.kt").write_text("""package com.example.inventory
class InventoryTest { fun testReserve() { assert(InventoryService().reserveStock("A", 1)) } }
""")
    _write_manifest("kotlin", "src/main/kotlin/com/example/inventory/InventoryService.kt", "reserveStock", "InventoryService", [
        ("src/main/kotlin/com/example/inventory/InventoryService.kt", "reserveStock", "DEFINES_TARGET", "defines", False, False, False, False, False, False, False, False),
        ("src/main/kotlin/com/example/inventory/WarehouseDispatcher.kt", "allocateItems", "CALLS_DIRECT", "calls", True, False, False, False, False, False, True, True),
        ("src/main/kotlin/com/example/inventory/StockAllocator.kt", "dispatch", "DISPATCHES_INDIRECT", "dispatches_indirect", False, True, False, False, False, False, True, True),
        ("src/main/kotlin/com/example/inventory/InventoryFacade.kt", None, "EXPOSES_PACKAGE", "exposes_package", False, False, False, True, False, False, True, True),
        ("src/main/kotlin/com/example/audit/AuditMetrics.kt", "reserveStock", "NEGATIVE_CONTROL", "none", False, False, False, False, True, False, False, False),
        ("src/main/kotlin/com/example/inventory/DynamicDispatcher.kt", None, "HEURISTIC_CANDIDATE", "connects_to", False, False, False, False, False, True, False, True),
        ("src/test/kotlin/com/example/inventory/InventoryTest.kt", "testReserve", "COVERS_TEST", "covers_test", True, False, True, False, False, False, True, True),
    ])

    # 10. C#
    cs_dir = HOLDOUT_FIXTURE_ROOT / "csharp"
    (cs_dir / "Services").mkdir(parents=True, exist_ok=True)
    (cs_dir / "Audit").mkdir(parents=True, exist_ok=True)
    (cs_dir / "Tests").mkdir(parents=True, exist_ok=True)
    (cs_dir / "Phase11Holdout.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>\n')
    (cs_dir / "Services" / "InventoryService.cs").write_text("""namespace Holdout.Services;
public class InventoryService { public bool ReserveStock(string sku, int qty) => qty > 0; }
""")
    (cs_dir / "Services" / "WarehouseDispatcher.cs").write_text("""namespace Holdout.Services;
public class WarehouseDispatcher {
    private readonly InventoryService _svc = new();
    public bool AllocateItems(string sku, int qty) => _svc.ReserveStock(sku, qty);
}
""")
    (cs_dir / "Services" / "StockAllocator.cs").write_text("""namespace Holdout.Services;
public interface IReceiver { bool ReserveStock(string sku, int qty); }
public class StockAllocator {
    private readonly IReceiver _r;
    public StockAllocator(IReceiver r) { _r = r; }
    public bool Dispatch(string sku, int qty) => _r.ReserveStock(sku, qty);
}
""")
    (cs_dir / "Services" / "InventoryFacade.cs").write_text("namespace Holdout.Services;\npublic static class InventoryFacade { public static InventoryService Instance { get; } = new(); }\n")
    (cs_dir / "Audit" / "AuditMetrics.cs").write_text("namespace Holdout.Audit;\npublic class AuditMetrics { public bool ReserveStock(string id) => true; }\n")
    (cs_dir / "Services" / "DynamicDispatcher.cs").write_text("namespace Holdout.Services;\npublic class DynamicDispatcher {}\n")
    (cs_dir / "Tests" / "InventoryTests.cs").write_text("""namespace Holdout.Tests;
using Holdout.Services;
public class InventoryTests { public void TestReserve() { if (!new InventoryService().ReserveStock("A", 1)) throw new System.Exception(); } }
""")
    _write_manifest("csharp", "Services/InventoryService.cs", "ReserveStock", "InventoryService", [
        ("Services/InventoryService.cs", "ReserveStock", "DEFINES_TARGET", "defines", False, False, False, False, False, False, False, False),
        ("Services/WarehouseDispatcher.cs", "AllocateItems", "CALLS_DIRECT", "calls", True, False, False, False, False, False, True, True),
        ("Services/StockAllocator.cs", "Dispatch", "DISPATCHES_INDIRECT", "dispatches_indirect", False, True, False, False, False, False, True, True),
        ("Services/InventoryFacade.cs", None, "EXPOSES_PACKAGE", "exposes_package", False, False, False, True, False, False, True, True),
        ("Audit/AuditMetrics.cs", "ReserveStock", "NEGATIVE_CONTROL", "none", False, False, False, False, True, False, False, False),
        ("Services/DynamicDispatcher.cs", None, "HEURISTIC_CANDIDATE", "connects_to", False, False, False, False, False, True, False, True),
        ("Tests/InventoryTests.cs", "TestReserve", "COVERS_TEST", "covers_test", True, False, True, False, False, False, True, True),
    ])

    # 11. C++
    cpp_dir = HOLDOUT_FIXTURE_ROOT / "cpp"
    (cpp_dir / "include").mkdir(parents=True, exist_ok=True)
    (cpp_dir / "src").mkdir(parents=True, exist_ok=True)
    (cpp_dir / "tests").mkdir(parents=True, exist_ok=True)
    (cpp_dir / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)\nproject(HoldoutCpp)\n")
    (cpp_dir / "include" / "inventory_service.hpp").write_text("""#pragma once
#include <string>
namespace holdout {
class InventoryService {
public:
    bool reserveStock(const std::string& sku, int qty) { return qty > 0; }
};
}
""")
    (cpp_dir / "src" / "warehouse_dispatcher.cpp").write_text("""#include "inventory_service.hpp"
namespace holdout {
class WarehouseDispatcher {
    InventoryService svc_;
public:
    bool allocateItems(const std::string& sku, int qty) { return svc_.reserveStock(sku, qty); }
};
}
""")
    (cpp_dir / "src" / "stock_allocator.cpp").write_text("""#include <string>
namespace holdout {
class IReceiver { public: virtual ~IReceiver() = default; virtual bool reserveStock(const std::string& sku, int qty) = 0; };
class StockAllocator {
    IReceiver* r_;
public:
    StockAllocator(IReceiver* r) : r_(r) {}
    bool dispatch(const std::string& sku, int qty) { return r_->reserveStock(sku, qty); }
};
}
""")
    (cpp_dir / "include" / "api.hpp").write_text('#pragma once\n#include "inventory_service.hpp"\nnamespace holdout { using PublicService = InventoryService; }\n')
    (cpp_dir / "src" / "audit_metrics.cpp").write_text("""#include <string>
namespace audit {
class AuditMetrics { public: bool reserveStock(const std::string& id) { return true; } };
}
""")
    (cpp_dir / "src" / "dynamic_dispatcher.cpp").write_text("namespace holdout {}\n")
    (cpp_dir / "tests" / "test_inventory.cpp").write_text("""#include "inventory_service.hpp"
#include <cassert>
int main() { assert(holdout::InventoryService().reserveStock("A", 1)); return 0; }
""")
    _write_manifest("cpp", "include/inventory_service.hpp", "reserveStock", "InventoryService", [
        ("include/inventory_service.hpp", "reserveStock", "DEFINES_TARGET", "defines", False, False, False, False, False, False, False, False),
        ("src/warehouse_dispatcher.cpp", "allocateItems", "CALLS_DIRECT", "calls", True, False, False, False, False, False, True, True),
        ("src/stock_allocator.cpp", "dispatch", "DISPATCHES_INDIRECT", "dispatches_indirect", False, True, False, False, False, False, True, True),
        ("include/api.hpp", None, "EXPOSES_PACKAGE", "exposes_package", False, False, False, True, False, False, True, True),
        ("src/audit_metrics.cpp", "reserveStock", "NEGATIVE_CONTROL", "none", False, False, False, False, True, False, False, False),
        ("src/dynamic_dispatcher.cpp", None, "HEURISTIC_CANDIDATE", "connects_to", False, False, False, False, False, True, False, True),
        ("tests/test_inventory.cpp", "main", "COVERS_TEST", "covers_test", True, False, True, False, False, False, True, True),
    ])
    print("Created all 11 holdout datasets.")


def _write_manifest(language: str, target_file: str, target_symbol: str, target_container: str, records: list):
    recs = []
    for idx, (src_file, src_sym, cat, rel, is_d, is_ind, is_t, is_p, is_neg, is_heur, is_v_b, is_c_b) in enumerate(records, start=1):
        recs.append({
            "id": idx,
            "scenario_id": f"{language.upper()[:2]}_HOLDOUT_1",
            "target_file": target_file,
            "target_symbol": target_symbol,
            "source_file": src_file,
            "source_symbol": src_sym,
            "category": cat,
            "expected_relationship": rel,
            "evidence_standard": f"Holdout {cat}",
            "is_direct_invocation": is_d,
            "is_indirect_dispatch": is_ind,
            "is_test_coverage": is_t,
            "is_package_exposure": is_p,
            "is_negative_control": is_neg,
            "is_heuristic_candidate": is_heur,
            "is_verified_broad_impact": is_v_b,
            "is_candidate_broad_impact": is_c_b,
        })
    manifest = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "language": language,
        "version": "1.0.0-holdout",
        "dataset": "holdout",
        "fixture_root": f"tests/fixtures/phase11_transfer/{language if language != 'dart' else 'dart_flutter'}",
        "description": f"{language.capitalize()} independent holdout dataset",
        "metadata": {
            "total_records": len(recs),
            "direct_invocations": sum(1 for r in recs if r["is_direct_invocation"]),
            "indirect_dispatch": sum(1 for r in recs if r["is_indirect_dispatch"]),
            "negative_controls": sum(1 for r in recs if r["is_negative_control"]),
            "package_exposures": sum(1 for r in recs if r["is_package_exposure"]),
            "test_coverage": sum(1 for r in recs if r["is_test_coverage"]),
            "heuristic_candidates": sum(1 for r in recs if r["is_heuristic_candidate"]),
        },
        "scenarios": [{
            "scenario_id": f"{language.upper()[:2]}_HOLDOUT_1",
            "description": f"Holdout scenario for {language}",
            "target_file": target_file,
            "target_symbol": target_symbol,
            "target_container": target_container,
        }],
        "records": recs,
    }
    (HOLDOUT_MANIFEST_ROOT / f"manifest_{language}.json").write_text(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    create_all_holdouts()
