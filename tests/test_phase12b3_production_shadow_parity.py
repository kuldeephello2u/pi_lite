"""Phase 12B.3 Tests: 11-Language Production-Adapter Shadow Indexing & Differential Parity."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sqlite3
import subprocess
import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import UnifiedImpactQuery
from mcp_server.semantic_index import (
    PRODUCTION_LANGUAGES,
    ProductionShadowBridge,
    SemanticIndexStore,
    ShadowParityComparator,
    ShadowQuerySpec,
    canonical_workspace_id,
)
from mcp_server.semantic_index.schema import SEMANTIC_INDEX_SCHEMA_VERSION


def _git_init_commit(root: Path) -> None:
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)


def _create_11lang_workspace(base: Path, lang: str) -> tuple[Path, ShadowQuerySpec]:
    ws = base / f"ws_{lang}"
    ws.mkdir(parents=True, exist_ok=True)

    if lang == "python":
        (ws / "pkg").mkdir()
        (ws / "pkg" / "__init__.py").write_text("from .core import process_order\n__all__ = ['process_order']\n", encoding="utf-8")
        (ws / "pkg" / "core.py").write_text(
            "def process_order(order_id: int) -> int:\n    return order_id * 2\n",
            encoding="utf-8",
        )
        (ws / "pkg" / "handler.py").write_text(
            "from .core import process_order\n\ndef handle(x: int) -> int:\n    return process_order(x)\n",
            encoding="utf-8",
        )
        (ws / "pkg" / "dynamic.py").write_text(
            "import pkg.core as core\n\ndef dispatch(name: str, val: int):\n    fn = getattr(core, name)\n    return fn(val)\n",
            encoding="utf-8",
        )
        (ws / "tests").mkdir()
        (ws / "tests" / "test_core.py").write_text(
            "from pkg.core import process_order\n\ndef test_process_order():\n    assert process_order(3) == 6\n",
            encoding="utf-8",
        )
        q = ShadowQuerySpec(files=("pkg/core.py",), symbols=("process_order",))

    elif lang == "rust":
        (ws / "src").mkdir()
        (ws / "Cargo.toml").write_text('[package]\nname = "demo"\nversion = "0.1.0"\n', encoding="utf-8")
        (ws / "src" / "lib.rs").write_text("pub mod engine;\npub use engine::compute;\n", encoding="utf-8")
        (ws / "src" / "engine.rs").write_text(
            "pub fn compute(x: i32) -> i32 {\n    x + 1\n}\n\n"
            "#[cfg(test)]\nmod tests {\n    use super::compute;\n    #[test]\n    fn test_compute() { assert_eq!(compute(1), 2); }\n}\n",
            encoding="utf-8",
        )
        (ws / "src" / "caller.rs").write_text(
            "use crate::engine::compute;\npub fn run() -> i32 { compute(4) }\n",
            encoding="utf-8",
        )
        q = ShadowQuerySpec(files=("src/engine.rs",), symbols=("compute",))

    elif lang == "go":
        (ws / "go.mod").write_text("module example.com/demo\n\ngo 1.21\n", encoding="utf-8")
        (ws / "core.go").write_text(
            "package demo\n\ntype ReportBuilder struct{}\n\nfunc (b *ReportBuilder) BuildReport(id int) int {\n\treturn id + 1\n}\n",
            encoding="utf-8",
        )
        (ws / "caller.go").write_text(
            "package demo\n\nfunc Run() int {\n\tb := &ReportBuilder{}\n\treturn b.BuildReport(7)\n}\n",
            encoding="utf-8",
        )
        (ws / "core_test.go").write_text(
            'package demo\n\nimport "testing"\n\nfunc TestBuildReport(t *testing.T) {\n\tb := &ReportBuilder{}\n\tif b.BuildReport(1) != 2 { t.Fatal("bad") }\n}\n',
            encoding="utf-8",
        )
        q = ShadowQuerySpec(files=("core.go",), symbols=("BuildReport",))

    elif lang == "javascript":
        (ws / "package.json").write_text('{"name": "demo-js", "main": "index.js"}\n', encoding="utf-8")
        (ws / "core.js").write_text("function formatPrice(v) { return `$${v}`; }\nmodule.exports = { formatPrice };\n", encoding="utf-8")
        (ws / "index.js").write_text("const { formatPrice } = require('./core');\nmodule.exports = { formatPrice };\n", encoding="utf-8")
        (ws / "service.js").write_text("const { formatPrice } = require('./core');\nfunction render(x) { return formatPrice(x); }\nmodule.exports = { render };\n", encoding="utf-8")
        (ws / "core.test.js").write_text("const { formatPrice } = require('./core');\ntest('fmt', () => formatPrice(10));\n", encoding="utf-8")
        q = ShadowQuerySpec(files=("core.js",), symbols=("formatPrice",))

    elif lang == "typescript":
        (ws / "package.json").write_text('{"name": "demo-ts"}\n', encoding="utf-8")
        (ws / "src").mkdir()
        (ws / "src" / "parser.ts").write_text(
            "export class SchemaParser {\n  parse(raw: string): string { return raw.trim(); }\n}\n",
            encoding="utf-8",
        )
        (ws / "src" / "index.ts").write_text("export { SchemaParser } from './parser';\n", encoding="utf-8")
        (ws / "src" / "api.ts").write_text(
            "import { SchemaParser } from './parser';\nexport function handle(p: SchemaParser, s: string) { return p.parse(s); }\n",
            encoding="utf-8",
        )
        (ws / "src" / "parser.test.ts").write_text(
            "import { SchemaParser } from './parser';\nconst p = new SchemaParser();\np.parse('a');\n",
            encoding="utf-8",
        )
        q = ShadowQuerySpec(files=("src/parser.ts",), symbols=("parse",))

    elif lang == "java":
        (ws / "src" / "main" / "java" / "demo").mkdir(parents=True)
        (ws / "src" / "test" / "java" / "demo").mkdir(parents=True)
        (ws / "src" / "main" / "java" / "demo" / "Builder.java").write_text(
            "package demo;\npublic class Builder {\n  public String buildSpec() { return \"ok\"; }\n}\n",
            encoding="utf-8",
        )
        (ws / "src" / "main" / "java" / "demo" / "Runner.java").write_text(
            "package demo;\npublic class Runner {\n  public String run(Builder b) { return b.buildSpec(); }\n}\n",
            encoding="utf-8",
        )
        (ws / "src" / "test" / "java" / "demo" / "BuilderTest.java").write_text(
            "package demo;\npublic class BuilderTest {\n  public void testBuild() { new Builder().buildSpec(); }\n}\n",
            encoding="utf-8",
        )
        q = ShadowQuerySpec(files=("src/main/java/demo/Builder.java",), symbols=("buildSpec",))

    elif lang == "php":
        (ws / "composer.json").write_text('{"autoload": {"psr-4": {"Demo\\\\": "src/"}}}\n', encoding="utf-8")
        (ws / "src").mkdir()
        (ws / "tests").mkdir()
        (ws / "src" / "Logger.php").write_text(
            "<?php\nnamespace Demo;\nclass Logger {\n    public function addRecord(string $msg): void {}\n}\n",
            encoding="utf-8",
        )
        (ws / "src" / "Service.php").write_text(
            "<?php\nnamespace Demo;\nclass Service {\n    public function work(Logger $l): void { $l->addRecord('x'); }\n}\n",
            encoding="utf-8",
        )
        (ws / "tests" / "LoggerTest.php").write_text(
            "<?php\nnamespace Demo\\Tests;\nuse Demo\\Logger;\nclass LoggerTest {\n    public function testAdd(): void { (new Logger())->addRecord('t'); }\n}\n",
            encoding="utf-8",
        )
        q = ShadowQuerySpec(files=("src/Logger.php",), symbols=("addRecord",))

    elif lang == "dart":
        (ws / "pubspec.yaml").write_text("name: demo_dart\n", encoding="utf-8")
        (ws / "lib" / "src").mkdir(parents=True)
        (ws / "test").mkdir()
        (ws / "lib" / "src" / "subject.dart").write_text(
            "class BehaviorSubject {\n  BehaviorSubject.seeded(int val);\n  void add(int val) {}\n}\n",
            encoding="utf-8",
        )
        (ws / "lib" / "demo_dart.dart").write_text("export 'src/subject.dart';\n", encoding="utf-8")
        (ws / "lib" / "src" / "consumer.dart").write_text(
            "import 'subject.dart';\nvoid emitValue() {\n  final s = BehaviorSubject.seeded(1);\n  s.add(2);\n}\n",
            encoding="utf-8",
        )
        (ws / "test" / "subject_test.dart").write_text(
            "import '../lib/src/subject.dart';\nvoid main() { BehaviorSubject.seeded(5); }\n",
            encoding="utf-8",
        )
        q = ShadowQuerySpec(files=("lib/src/subject.dart",), symbols=("seeded",))

    elif lang == "kotlin":
        (ws / "src" / "commonMain" / "kotlin" / "demo").mkdir(parents=True)
        (ws / "src" / "commonTest" / "kotlin" / "demo").mkdir(parents=True)
        (ws / "src" / "commonMain" / "kotlin" / "demo" / "Codec.kt").write_text(
            "package demo\nfun String.encodeUtf8(): ByteArray = this.toByteArray()\n",
            encoding="utf-8",
        )
        (ws / "src" / "commonMain" / "kotlin" / "demo" / "Client.kt").write_text(
            "package demo\nfun send(msg: String): ByteArray = msg.encodeUtf8()\n",
            encoding="utf-8",
        )
        (ws / "src" / "commonTest" / "kotlin" / "demo" / "CodecTest.kt").write_text(
            'package demo\nfun testEncode() { "abc".encodeUtf8() }\n',
            encoding="utf-8",
        )
        q = ShadowQuerySpec(files=("src/commonMain/kotlin/demo/Codec.kt",), symbols=("encodeUtf8",))

    elif lang == "csharp":
        (ws / "src").mkdir()
        (ws / "tests").mkdir()
        (ws / "src" / "Mediator.cs").write_text(
            "namespace Demo {\n  public interface IMediator { void Send(string req); }\n  public class Mediator : IMediator {\n    public void Send(string req) {}\n  }\n}\n",
            encoding="utf-8",
        )
        (ws / "src" / "Controller.cs").write_text(
            "namespace Demo {\n  public class Controller {\n    public void Handle(IMediator m) { m.Send(\"go\"); }\n  }\n}\n",
            encoding="utf-8",
        )
        (ws / "tests" / "MediatorTests.cs").write_text(
            "namespace Demo.Tests {\n  using Demo;\n  public class MediatorTests {\n    public void TestSend() { new Mediator().Send(\"x\"); }\n  }\n}\n",
            encoding="utf-8",
        )
        q = ShadowQuerySpec(files=("src/Mediator.cs",), symbols=("Send",))

    elif lang == "cpp":
        (ws / "include").mkdir()
        (ws / "src").mkdir()
        (ws / "test").mkdir()
        (ws / "include" / "formatter.h").write_text(
            "#pragma once\n#define ENABLE_FAST_FMT 1\nint format_val(int x);\n",
            encoding="utf-8",
        )
        (ws / "src" / "formatter.cpp").write_text(
            '#include "../include/formatter.h"\nint format_val(int x) { return x + 1; }\n',
            encoding="utf-8",
        )
        (ws / "src" / "app.cpp").write_text(
            '#include "../include/formatter.h"\nint run_app() {\n#ifdef ENABLE_FAST_FMT\n  return format_val(9);\n#else\n  return 0;\n#endif\n}\n',
            encoding="utf-8",
        )
        (ws / "test" / "formatter_test.cpp").write_text(
            '#include "../include/formatter.h"\nvoid test_fmt() { format_val(1); }\n',
            encoding="utf-8",
        )
        q = ShadowQuerySpec(files=("src/formatter.cpp",), symbols=("format_val",))
    else:
        raise ValueError(lang)

    _git_init_commit(ws)
    return ws, q


@pytest.mark.parametrize("lang", sorted(PRODUCTION_LANGUAGES))
def test_11_language_production_shadow_build_and_strict_parity(tmp_path: Path, lang: str) -> None:
    """Every one of the 11 production adapters builds a shadow generation with zero parity diffs."""
    ws, q = _create_11lang_workspace(tmp_path, lang)
    store = SemanticIndexStore(tmp_path / f"{lang}.shadow.db")
    bridge = ProductionShadowBridge(store)
    comparator = ShadowParityComparator(store)

    res = bridge.build_full(ws, [q])
    assert res.mode == "full"
    assert res.files_rebuilt > 0
    assert store.db_path.is_file()

    with store.open_pinned_read_session(canonical_workspace_id(ws), pinned_generation_id=res.generation_id) as reader:
        assert reader.generation.schema_version == SEMANTIC_INDEX_SCHEMA_VERSION
        files = reader.get_files()
        assert any(f.language == lang for f in files)
        edges = reader.get_edges()
        assert len(edges) > 0, f"Expected real production adapter edges for {lang}"

    parity = comparator.compare_query(ws, q)
    assert parity.is_parity_pass, f"{lang} parity mismatch: {parity}"


def test_production_engine_responses_unchanged_by_shadow_store(tmp_path: Path) -> None:
    """Shadow index build & mutations must never alter production `UnifiedImpactEngine` outputs."""
    ws, q = _create_11lang_workspace(tmp_path, "python")
    uq = UnifiedImpactQuery(
        files=list(q.files),
        symbols=list(q.symbols),
        workspace_root=str(ws),
        include_code=True,
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    before = asyncio.run(UnifiedImpactEngine().analyze(uq)).to_dict()

    store = SemanticIndexStore(tmp_path / "shadow.db")
    ProductionShadowBridge(store).build_full(ws, [q])
    # Also ensure production workspace didn't receive unrequested `.pi_lite` noise in clean git
    st = subprocess.run(["git", "status", "--porcelain"], cwd=ws, capture_output=True, text=True, check=True)
    assert st.stdout.strip() == ""

    after = asyncio.run(UnifiedImpactEngine().analyze(uq)).to_dict()
    for d in (before, after):
        d.get("metrics", {}).pop("duration_ms", None)
    assert json.dumps(before, sort_keys=True) == json.dumps(after, sort_keys=True)


def test_comparator_never_weakens_and_detects_injected_edge_and_snapshot_diffs(tmp_path: Path) -> None:
    """Tampering SQLite call_edges tier/conditional/line/drop MUST fail strict differential parity."""
    ws, q = _create_11lang_workspace(tmp_path, "python")
    db_path = tmp_path / "tamper.db"
    store = SemanticIndexStore(db_path)
    res = ProductionShadowBridge(store).build_full(ws, [q])
    comparator = ShadowParityComparator(store)
    assert comparator.compare_query(ws, q).is_parity_pass

    # Mutate SQLite call_edges directly (downgrade tier + flip is_conditional)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(
            "UPDATE call_edges SET tier = 'unresolved', is_conditional = 1 WHERE generation_id = ?",
            (res.generation_id,),
        )
        conn.commit()
    finally:
        conn.close()

    tampered_report = comparator.compare_query(ws, q)
    assert not tampered_report.is_parity_pass
    assert len(tampered_report.edge_mismatches) > 0

    # Also test deleting a row breaks parity explicitly
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "DELETE FROM call_edges WHERE generation_id = ? AND rowid = (SELECT MIN(rowid) FROM call_edges WHERE generation_id = ?)",
            (res.generation_id, res.generation_id),
        )
        conn.commit()
    finally:
        conn.close()

    deleted_report = comparator.compare_query(ws, q)
    assert not deleted_report.is_parity_pass
    assert len(deleted_report.missing_edges) >= 1
