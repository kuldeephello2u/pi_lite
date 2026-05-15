# Antigravity Outcome Protocol

Pi Lite measures whether agent tool usage is followed by a useful task outcome. This is a telemetry correlation protocol, not a proof system.

## Meaning Of `usage only; outcome signal missing`

This signal means:

```text
Pi Lite saw an MCP tool call, but did not see a later task outcome event.
```

It does not automatically mean the tool was bad. It means the telemetry loop is incomplete.

## Required Task Pattern

For every real Antigravity task, use the same `task_id` across the full workflow:

```text
task_started
  -> one or more Pi Lite analysis tools
  -> one or more outcome helpers
```

Example:

```text
task_started(task_id="fix_auth_timeout", workspace="/path/to/repo", intent="debug timeout")
analyze_impact(symbol="AuthClient", task_id="fix_auth_timeout", workspace="/path/to/repo")
inspect_file(path="backend/auth/client.py", task_id="fix_auth_timeout", workspace="/path/to/repo")
edit_completed(task_id="fix_auth_timeout", workspace="/path/to/repo")
tests_run(task_id="fix_auth_timeout", workspace="/path/to/repo", success=true)
commit_created(task_id="fix_auth_timeout", workspace="/path/to/repo")
```

## Outcome Helpers

Use these helper tools instead of free-form outcome strings where possible:

| Helper | Meaning |
|---|---|
| `task_started` | The agent began a real task. This starts correlation but does not close the loop. |
| `edit_completed` | Code or documentation was changed. |
| `tests_run` | A validation command or test suite was run. Use `success=false` when tests failed. |
| `commit_created` | The work was committed. |
| `task_abandoned` | The task was intentionally stopped after analysis or risk review. |

## What Closes The Loop

`task_started` alone does not close the loop.

Loop-closing events are:

- `edit_completed`
- `tests_run`
- `commit_created`
- `task_abandoned`

## Interpretation Rules

- Tool usage followed by an outcome is evidence of usefulness, not proof.
- Tool usage followed by `task_abandoned` can still be valuable if the tool helped avoid a risky edit.
- Missing outcomes should be treated as incomplete telemetry, not a tool failure.
- Do not fabricate outcomes. Missing telemetry is better than fake telemetry.

## Dashboard Status Guide

| Dashboard status | Interpretation |
|---|---|
| `usage only; outcome signal missing` | Tool was called, but no matching outcome was recorded. |
| `useful signal observed` | Tool usage was followed by a recorded useful outcome. |
| `early signal: abandonment observed` | A task was abandoned after usage; inspect context before judging usefulness. |
| `needs attention` | Enough samples show repeated friction such as high failures, high latency, or high abandonment. |

## Agent Rule

For every Antigravity task:

```text
1. Record `task_started`.
2. Use Pi Lite tools as needed.
3. Record at least one loop-closing outcome before ending the task.
```

If the task had no code change and no tests, record `task_abandoned` with the same `task_id` if the task was intentionally stopped.
