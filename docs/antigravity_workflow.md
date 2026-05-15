# Antigravity Workflow With Pi Lite

Use this workflow when Antigravity is developing a target repository with Pi Lite available as an MCP tool provider.

## Golden Rule

Pi Lite is the analysis tool. The target repository is the project being changed.

Always state both paths:

```text
Target repo: /path/to/target-project
Pi Lite repo: /path/to/pi_lite
```

Do not edit the Pi Lite repository unless the task is explicitly about Pi Lite itself.

## Start Pi Lite

From the Pi Lite repository:

```bash
bash pi_lite_start.sh --root /path/to/target-project
```

Then open:

```text
http://127.0.0.1:8765
```

## Standard Task Prompt

```text
Target repository: /path/to/target-project

Use Pi Lite only as an analysis tool.
Do not edit or commit anything in /path/to/pi_lite.
All changes must be inside the target repository only.

Record task_started with a unique task_id.
Use Pi Lite before editing.
Summarize Pi Lite findings.
Make the smallest safe target-repo change only after impact/context is understood.
Run relevant tests.
Record the final outcome: edit_completed, tests_run, commit_created, or task_abandoned.

Task:
<actual task here>
```

## Recommended Tool Sequence

For architecture or unfamiliar areas:

```text
record_outcome(task_started)
check_architecture
scan_topology
trace_service_flow
record_outcome(task_completed or task_abandoned)
```

For focused code changes:

```text
record_outcome(task_started)
inspect_file
analyze_impact
trace_dependencies if impact is unclear
edit target repo
run tests
record_outcome(edit_completed)
record_outcome(tests_run)
record_outcome(commit_created if committed)
```

For risky refactors:

```text
record_outcome(task_started)
check_architecture
analyze_impact
trace_dependencies
abandon if impact is broad or unclear
record_outcome(task_abandoned)
```

## What To Measure

Use the dashboard to track:

- tasks observed
- tasks using Pi Lite
- average calls per task
- followed by edit
- followed by commit
- tasks abandoned
- tool failures
- tool latency
- tool-level abandonment only when explicitly logged

## Expected Healthy Pattern

```text
Pi Lite usage rate: 90-100%
Avg calls per task: 2-6
Some tasks followed by edit
Some tasks followed by commit
Some risky tasks intentionally abandoned
No infrastructure warnings
```

## Sharp Edges

- If tools fail, confirm the substrate is running.
- `scan_topology` is deeper and may take around 1-1.5s on medium projects.
- `record_outcome` is telemetry only; it is not a development tool.
- Task-level abandonment should not mark every tool abandoned.
