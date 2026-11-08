# Pi Lite Phase 11 — Language Capability Matrix

**Milestone**: Phase 11 — Multi-Language Semantic Accuracy  
**Document**: Language Capability Matrix & Architecture Specification  
**Engine Architecture**: Unified Impact Engine with Language-Aware Semantic Adapters  
**Authoritative Core**: CBM / SQLite Graph, Bounded Cache, Git Working-Tree Freshness  
**Date**: 2026-11-08  

---

## 1. Unified Core & Language-Aware Semantic Adapter Layer

Pi Lite operates as a **single deterministic code-intelligence engine** serving common MCP contracts. Rather than introducing language-specific databases or multiple independent graph indexes, Pi Lite utilizes a modular **Language-Aware Semantic Adapter Layer** operating over the shared CBM / SQLite topology substrate.

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                       Pi Lite Unified Impact Engine                         │
│   Common MCP Tools · CBM/SQLite Graph · Git Freshness · Provenance Ledger   │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │
     ┌─────────────────────────────────┴─────────────────────────────────┐
     │           Language-Aware Semantic Adapter Layer                   │
     │  ┌────────────┬────────────┬────────────┬────────────┬─────────┐  │
     │  │   Python   │    Rust    │     Go     │ JavaScript │TS (sep) │  │
     │  ├────────────┼────────────┼────────────┼────────────┼─────────┤  │
     │  │    Java    │    PHP     │Dart/Flutter│   Kotlin   │ C#/.NET │  │
     │  ├────────────┴────────────┴────────────┴────────────┴─────────┤  │
     │  │                          C++ / CMake                        │  │
     │  └─────────────────────────────────────────────────────────────┘  │
     └─────────────────────────────────┬─────────────────────────────────┘
                                       │
┌──────────────────────────────────────┴──────────────────────────────────────┐
│                    Normalized Evidence-Aware Relationships                  │
│  calls · dispatches_indirect · covers_test · exposes_package · connects_to  │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │
┌──────────────────────────────────────┴──────────────────────────────────────┐
│                          Verified Impact Report                             │
│  Precision · Recall · Confidence Tiers · Explicit Uncertainty Indicators    │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Core Invariants
1. **Honest Uncertainty**: Syntax recognition alone must never be claimed as verified semantic resolution. If receiver types or imports cannot be resolved statically, edges must be emitted with `ResolutionEvidence.HEURISTIC_TEXTUAL` or `UNKNOWN` and isolated into `heuristic_candidates`.
2. **Decoupled Language Metrics**: Precision, recall, and broad coverage are calculated and evaluated separately per language. Optimizing one language must not regress another.
3. **No Secondary Authority**: Adapters read and populate the unified `UnifiedImpactEdge` and `ImpactedEntity` models without inventing custom external databases.

---

## 2. Cross-Language Capability Matrix

| # | Language / Stack | Primary AST & Semantic Parsing | Direct Invocation Mechanism | Indirect Dispatch Mechanism | Module & Path Resolution | Negative Control Invariant | Uncertainty Boundary |
|---|---|---|---|---|---|---|---|
| **1** | **Python** | Python `ast` + CBM symbol index | Exact AST `Call` node with imported module stem or aliased receiver | Injected class instance receiver (`self.worker.run()`) | `import x`, `from x.y import z`, `__init__.py` re-exports | Unlinked same-name functions across unrelated files isolated | Dynamic `getattr()`, `*args/**kwargs` dynamic dispatch |
| **2** | **Rust** | `syn` / `rustc` structural AST + CBM | `CallExpr` / `MethodCallExpr` with explicit type binding | Trait implementation (`impl Trait for Struct`) & dispatch | `mod.rs`, `lib.rs`, `pub use` re-exports, `crate::` paths | Same-name methods on unrelated structs strictly segregated | Procedural macros (`#[derive(...)]`), dynamic trait objects (`&dyn Trait`) |
| **3** | **Go** | `go/ast` + `go/types` | Call expressions on resolved package or receiver identifier | Interface satisfaction (implicit method sets, struct embedding) | `import` with package aliases, Go modules (`go.mod`) | Same-name methods on unrelated structs rejected | Reflection (`reflect.ValueOf`), empty interface type assertions |
| **4** | **JavaScript (Node.js)** | Babel / Acorn parser + CBM | Direct function invocation or module method call | Prototype inheritance (`Object.create`, `prototype.fn`) | CommonJS `require()`, ES6 `import`, `module.exports` | Unanchored function calls without import link segregated | Dynamic `require(variable)`, `eval()`, runtime monkey-patching |
| **5** | **TypeScript** | TypeScript AST (`tsc`) + CBM | Statically typed call site with verified receiver interface | Interface dispatch, generic class methods (`Container<T>`) | `tsconfig.json` path aliases (`@services/*`), barrel exports | Same-name interface methods across unrelated namespaces segregated | Type assertions (`as any`), ambient declarations (`declare`) |
| **6** | **Java** | JavaParser / Tree-sitter + CBM | Static method calls, explicit `new Service().call()` | Interface implementation (`implements`), abstract inheritance | Package imports (`import com.org.Service;`), package-private | Overloaded methods with mismatched parameter types rejected | Spring reflection `@Autowired` dynamic injection, CGLIB proxies |
| **7** | **PHP** | PHP-Parser + CBM | Class method invocation (`$obj->method()`, `Class::method()`) | Interface implementation, Trait usage (`use LoggableTrait`) | Composer PSR-4 autoloading (`App\` -> `app/`), namespaces | Functions in unrelated namespaces with identical names rejected | Laravel service container magic (`app()->make()`), dynamic `$$var` |
| **8** | **Dart / Flutter** | Dart Analyzer AST + CBM | Direct constructor & method invocations (`service.fetch()`) | Abstract class implementations, mixins (`with CacheMixin`) | `package:app/...` URIs, library part files (`part of`) | Same-name widget callbacks in unrelated trees rejected | Runtime `InheritedWidget` dynamic context lookup without type parameter |
| **9** | **Kotlin** | Kotlin Compiler PSI / Tree-sitter + CBM | Function and method invocations, extension functions | Interface implementation, class delegation (`by delegate`) | Package imports, Gradle multi-module project paths | Same-name extension functions on different receiver types rejected | Reflection (`::class.members`), synthetic Android view bindings |
| **10** | **C# / .NET** | Roslyn AST / Tree-sitter + CBM | Method calls on typed variables, static utility calls | Interface implementation (`IService`), abstract override | Namespaces (`using System.Services;`), project references | Extension methods with non-matching receiver types rejected | Dependency Injection runtime resolution, dynamic DLR (`dynamic`) |
| **11** | **C++** | Clang AST / Tree-sitter + CBM | Function and member calls (`obj.exec()`, `ptr->exec()`) | Virtual method dispatch (vtables, `virtual ... override`) | `#include` headers, CMake include directories, namespaces | Same-name functions in different namespaces rejected | Preprocessor token pasting (`##`), unspecialized templates |

---

## 3. Detailed Language Specifications

### 1. Python
- **Direct Calls**: Syntactic AST `Call` nodes paired with verified module imports (`from x.y import z`).
- **Indirect Dispatch**: Injected container dependencies where receiver type is assigned or bound in constructor.
- **Exposure**: Multi-hop `__init__.py` re-exports (`exposes_package` -> `declares_method`).
- **Tests**: Pytest conventions (`test_*.py`), negative assertions (`assert_not_called`), container tests.
- **Negative Controls**: Unlinked functions in unrelated files matching method stem.

### 2. Rust
- **Direct Calls**: Function calls `crate::module::func()` and struct method calls `worker.process()` with resolved struct type.
- **Indirect Dispatch**: Trait methods invoked through trait bounds (`fn run<T: Runner>(r: T)` or `r.execute()`).
- **Exposure**: `pub use path::Symbol;` in `mod.rs` or `lib.rs`.
- **Tests**: `#[cfg(test)]` modules, `#[test]` functions, integration tests under `tests/`.
- **Negative Controls**: Structs implementing a method with the same name without implementing the target trait.
- **Uncertainty**: Dynamic trait objects `Box<dyn Trait>` without runtime type attribution.

### 3. Go
- **Direct Calls**: Package function calls `pkg.DoSomething()` and method calls `s.DoSomething()` with resolved receiver struct.
- **Indirect Dispatch**: Interface calls where concrete struct implicitly satisfies the interface method signature.
- **Exposure**: Capitalized identifiers (`ExportedFunc`) within package boundaries.
- **Tests**: `*_test.go` files, `Test*(t *testing.T)` functions.
- **Negative Controls**: Methods with identical names on non-satisfying structs.
- **Uncertainty**: Unchecked type assertions `x.(interface{})` and reflection calls.

### 4. JavaScript (Node.js)
- **Direct Calls**: Named function invocations and object method calls anchored by `const api = require('./api')` or `import { api }`.
- **Indirect Dispatch**: Prototype chain dispatch (`Child.prototype = Object.create(Parent.prototype)`).
- **Exposure**: `module.exports = { api }` and `export const api`.
- **Tests**: Mocha/Jest test suites (`describe()`, `it()`, `test()`).
- **Negative Controls**: Global or unanchored function calls with matching names in unrelated modules.
- **Uncertainty**: `eval()`, dynamic variable requires `require(moduleName)`.

### 5. TypeScript
- **Direct Calls**: Statically typed calls where TypeScript symbol table resolves identifier to target declaration.
- **Indirect Dispatch**: Interface calls `processor.execute()` resolved against implementing classes.
- **Exposure**: Barrel exports `export * from './service'` and namespace exports.
- **Tests**: Jest/Vitest/Playwright suites with typed mocks (`jest.mocked()`).
- **Negative Controls**: Same-name method signatures across disjoint ambient types.
- **Uncertainty**: `any` casts, dynamic property access `obj[computedKey]()`.

### 6. Java (Spring Boot)
- **Direct Calls**: Direct class method invocations with explicit import statement (`import com.example.service.OrderService`).
- **Indirect Dispatch**: Interface method calls where concrete class implements interface (`public class OrderServiceImpl implements OrderService`).
- **Exposure**: Public class methods and Spring REST controllers (`@RestController`, `@Service`).
- **Tests**: JUnit 4/5 (`@Test`), Mockito assertions (`verify(mock, never()).execute()`).
- **Negative Controls**: Methods with identical names in different packages with different signatures.
- **Uncertainty**: Dynamic Spring `@Autowired` injection where multiple qualifiers exist.

### 7. PHP (Laravel / Symfony)
- **Direct Calls**: Fully qualified or imported namespace calls (`use App\Services\PaymentService; $payment->charge();`).
- **Indirect Dispatch**: Interface implementations and Trait inclusions (`class OrderProcessor { use Transactional; }`).
- **Exposure**: Composer PSR-4 root namespaces and Laravel Service Providers.
- **Tests**: PHPUnit (`public function testCharge()`), Pest test blocks.
- **Negative Controls**: Global procedural functions matching method names in unrelated files.
- **Uncertainty**: Magic methods `__call()`, `__callStatic()`, and dynamic facade resolution.

### 8. Dart / Flutter
- **Direct Calls**: Direct method invocations on typed class instances (`final api = ApiClient(); api.get();`).
- **Indirect Dispatch**: Abstract class interface implementation and class mixins (`class Repository with NetworkClient`).
- **Exposure**: Library public exports (`export 'src/models.dart';`).
- **Tests**: `testWidgets()`, `test()`, Mocktail / Mockito assertions.
- **Negative Controls**: Same-name methods on unrelated Flutter Widgets.
- **Uncertainty**: Untyped `dynamic` variables and runtime `BuildContext` dependency resolution.

### 9. Kotlin (Android / Gradle)
- **Direct Calls**: Explicit package imports and direct method calls (`val service = Service(); service.run()`).
- **Indirect Dispatch**: Extension functions resolved on specific receiver types, and class delegation (`class S by delegate`).
- **Exposure**: Public top-level functions and companion object methods.
- **Tests**: JUnit 5, MockK (`verify(exactly = 0) { mock.run() }`).
- **Negative Controls**: Extension functions with the same name on incompatible receiver classes.
- **Uncertainty**: Kotlin reflection (`KFunction`) and dynamic coroutine dispatchers.

### 10. C# / .NET (ASP.NET Core)
- **Direct Calls**: Explicit namespace imports (`using App.Services;`) and direct method invocations.
- **Indirect Dispatch**: Interface implementations (`IService`) and extension methods matching receiver type.
- **Exposure**: Public classes in assembly, ASP.NET Core endpoints (`app.MapPost(...)`).
- **Tests**: xUnit (`[Fact]`), Moq (`mock.Verify(x => x.Run(), Times.Never())`).
- **Negative Controls**: Extension methods defined for different types.
- **Uncertainty**: Dynamic language runtime (`dynamic`), unconstrained reflection.

### 11. C++ (CMake)
- **Direct Calls**: Function calls within resolved namespaces (`app::services::execute()`) and member calls on concrete objects.
- **Indirect Dispatch**: Virtual method calls on base class pointers (`Base* ptr; ptr->execute()`).
- **Exposure**: Public header declarations (`.h` / `.hpp`) included by consumers.
- **Tests**: GoogleTest (`TEST()`, `EXPECT_CALL(mock, execute()).Times(0)`).
- **Negative Controls**: Static functions in disjoint translation units with identical names.
- **Uncertainty**: Preprocessor macro expansions, unspecialized templates, void pointer casts (`void*`).

---

## 4. Normalized Relationship and Evidence Schema

All 11 language adapters normalize discoveries into the standard schema:

```json
{
  "source": "symbol:CallerSymbol@file/path.ext",
  "target": "symbol:TargetSymbol@file/path.ext",
  "relationship": "calls | dispatches_indirect | covers_test | exposes_package | connects_to",
  "confidence": 0.50 - 1.0,
  "tier": "confirmed_direct | confirmed_transitive | inferred_contract | unresolved",
  "severity": "high | medium | low",
  "resolution_evidence": "STATIC_RESOLVED | RUNTIME_TRACED | HEURISTIC_TEXTUAL | UNKNOWN",
  "attributes": {
    "language": "rust | go | typescript | java | ...",
    "binding_strength": "exact_ast_symbol | receiver_type_resolved | inferred_container | docstring_assertion | unbound",
    "line_number": 123,
    "framework": "spring | laravel | flutter | actix | gin | express",
    "is_negative_control": false
  }
}
```

---

## 5. Development Roadmap for Phase 11 Adapters

To ensure rock-solid stability and zero cross-language regression, adapters will be developed sequentially with isolated accuracy gates:

1. **Phase 11A**: Ground-Truth Manifests & Benchmark Specification (All 11 languages).
2. **Phase 11B**: Baseline Measurement against `1e93258` (per-language precision/recall ledger).
3. **Phase 11C.1**: Rust Semantic Adapter (Traits, macros, re-exports).
4. **Phase 11C.2**: Go Semantic Adapter (Interfaces, receivers, package aliases).
5. **Phase 11C.3**: TypeScript & JavaScript Semantic Adapter (Path aliases, barrel exports, interfaces).
6. **Phase 11C.4**: Java & Kotlin Semantic Adapter (Spring DI, interfaces, extensions).
7. **Phase 11C.5**: C# & C++ Semantic Adapter (Interfaces, virtual dispatch, CMake).
8. **Phase 11C.6**: PHP & Dart/Flutter Semantic Adapter (Composer, widgets, providers).
9. **Phase 11D**: Cross-Language and Multi-Service Integration.
10. **Phase 11E**: Independent Multi-Repository Holdout Evaluation.
11. **Phase 11F**: Release Certification.

