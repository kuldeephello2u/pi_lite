# Example: Onboarding Polyglot & Generic Projects

Pi Lite's AST compiler (`codebase-memory-mcp`) natively supports **TypeScript, JavaScript, Go, and Rust** in addition to Python. This guide covers connecting non-Python repositories.

---

## 1. Onboarding a TypeScript / Node.js Repository

### Step 1: Indexing the Repository
```bash
TARGET_REPO="/home/developer/code/web-gateway"
PROJECT_ID="home-developer-code-web-gateway"

# 1. Run CBM indexer
~/.pi_lite/bin/codebase-memory-mcp cli index_repository \
  "{\"repo_path\": \"${TARGET_REPO}\"}"

# 2. Verify database
ls -la ~/.cache/codebase-memory-mcp/${PROJECT_ID}.db
```
CBM parses `.ts`, `.tsx`, `.js`, and `.jsx` files, compiling classes, exported functions, arrow functions, and imported modules into the property graph.

### Step 2: Querying Symbols
```python
# Locate controllers or route handlers
search_graph(name_pattern="AuthController.*")

# Trace caller dependencies across modules
trace_dependencies(symbol="AuthController.login", depth=2)
```

### Step 3: Test Runner Mapping (Jest / Vitest)
> [!NOTE]
> Automated command formatting in `test_selector.py` is currently tailored for Python (`pytest`). However, the list of affected test files (`plan.selected_test_files`) and the confidence tier evaluation are completely language-agnostic.
>
> Pass the selected test files directly to Jest or Vitest:

```bash
# Execute selected test files via Jest:
npx jest src/controllers/__tests__/auth.test.ts src/middleware/__tests__/auth_guard.test.ts

# Or via Vitest:
npx vitest run src/controllers/__tests__/auth.test.ts src/middleware/__tests__/auth_guard.test.ts
```

---

## 2. Onboarding a Go Repository

### Step 1: Indexing the Repository
```bash
TARGET_REPO="/home/developer/code/payment-service"
PROJECT_ID="home-developer-code-payment-service"

# Run CBM indexer
~/.pi_lite/bin/codebase-memory-mcp cli index_repository \
  "{\"repo_path\": \"${TARGET_REPO}\"}"
```
CBM parses `.go` packages, structs, receiver methods, and interfaces.

### Step 2: Querying Structs and Methods
```python
# Search for struct methods
search_graph(name_pattern="PaymentProcessor.*")
```

### Step 3: Go Test Runner Mapping
> [!NOTE]
> For Go repositories, resolve the impacted packages or test files from `plan.selected_test_files` and invoke `go test`:

```bash
# Run focused package tests for impacted files:
go test -v ./internal/payments/...
```

---

## 3. Working-Tree Overlay across Non-Python Projects

`WorkingTreeOverlay` detects Git status changes (`M`, `A`, `D`) for **all file types** in any repository.

* For Python, `WorkingTreeOverlay` performs in-depth AST tokenization to identify modified functions before they are committed.
* For TypeScript, Go, and other languages, file-level modifications and deletions are tracked in the overlay, while AST-level symbol extraction relies on CBM graph recompilation.

To refresh the graph after large refactorings in a non-Python repository:
```bash
~/.pi_lite/bin/codebase-memory-mcp cli index_repository \
  "{\"repo_path\": \"${TARGET_REPO}\"}"
```
This updates the database in place, ensuring subsequent queries reflect newly added methods and structs.
