# Example: Onboarding a Python / Pytest Project

This walkthrough demonstrates connecting an unfamiliar Python / FastAPI repository (`/home/developer/code/order-service`) to Pi Lite and executing the full agent development workflow.

---

## 1. Step 1: Initial Setup & Graph Compilation

```bash
# 1. Target repository
TARGET_REPO="/home/developer/code/order-service"

# 2. Derive project ID (replace slashes with dashes)
PROJECT_ID="home-developer-code-order-service"

# 3. Compile the CBM AST graph
~/.pi_lite/bin/codebase-memory-mcp cli index_repository \
  "{\"repo_path\": \"${TARGET_REPO}\"}"

# 4. Verify database creation
ls -lh ~/.cache/codebase-memory-mcp/${PROJECT_ID}.db

# 5. Record the indexed commit sidecar (enables safe worktree sharing)
HEAD_SHA=$(git -C "$TARGET_REPO" rev-parse HEAD)
python3 -c "
from mcp_server.worktree_resolver import record_database_indexed_commit
record_database_indexed_commit(
    '${HOME}/.cache/codebase-memory-mcp/${PROJECT_ID}.db',
    '$HEAD_SHA',
    '$TARGET_REPO',
    '$PROJECT_ID'
)
"
```

---

## 2. Step 2: Agent Task Initialization

In the chat turn, the agent declares DEV mode and initializes the task:

```python
task_started(
    mode="DEV",
    category="feature",
    intent="Add discount calculation to order checkout service",
    objective="Support promotional coupon codes during order total calculation",
    workspace="/home/developer/code/order-service"
)
```

---

## 3. Step 3: Graph Code Discovery

Instead of grepping or reading large files:

```python
# 1. Find the order calculation class and declared methods
search_graph(
    name_pattern="OrderService.*"
)
# Returns:
# - OrderService (Class, app/services/order.py, lines 20-180)
# - calculate_total (Method, app/services/order.py, lines 45-85)
# - apply_tax (Method, app/services/order.py, lines 86-120)

# 2. Read only the relevant method span into context (40 lines instead of 200)
read_file(
    Path="/home/developer/code/order-service/app/services/order.py",
    StartLine=45,
    EndLine=85
)
```

---

## 4. Step 4: Pre-Edit Impact Analysis

Before editing `app/services/order.py`:

```python
analyze_impact(
    file="app/services/order.py",
    workspace="/home/developer/code/order-service"
)
```

Returned output:
```json
{
  "symbols_analyzed": ["OrderService", "calculate_total"],
  "impacted_nodes": [
    {"file_path": "app/api/checkout_router.py", "relation": "CALLS"},
    {"file_path": "tests/test_order_service.py", "relation": "TESTS"},
    {"file_path": "tests/api/test_checkout_flow.py", "relation": "CALLS"}
  ],
  "aggregate_risk_score": 0.2
}
```

---

## 5. Step 5: Focused Inner-Loop Testing

1. The agent edits `app/services/order.py` and `tests/test_order_service.py`.
2. Records batch edit provenance:
   ```python
   edit_completed(
       files_changed=2,
       intent="Add coupon discount support in calculate_total",
       workspace="/home/developer/code/order-service"
   )
   ```
3. Runs the focused test slice identified by impact analysis:
   ```bash
   pytest tests/test_order_service.py -v
   ```
   Execution time: **0.8 seconds** (compared to 45 seconds for full suite).
4. Records test results:
   ```python
   tests_run(
       command="pytest tests/test_order_service.py -v",
       passed=14,
       failed=0,
       exit_code=0,
       duration_ms=820.0,
       workspace="/home/developer/code/order-service"
   )
   ```

---

## 6. Step 6: Full Regression & Commit

1. Run the full regression gate once:
   ```bash
   pytest tests/
   ```
2. Commit changes:
   ```bash
   git -C /home/developer/code/order-service commit -am "feat(order): add coupon code discount calculation"
   ```
3. Close the task in Pi Lite:
   ```python
   commit_created(
       intent="feat(order): add coupon code discount calculation",
       workspace="/home/developer/code/order-service"
   )
   postflight_batch(
       workspace="/home/developer/code/order-service"
   )
   ```
