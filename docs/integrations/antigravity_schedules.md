# Scheduled Digests Integration Guide

This guide details how to integrate the passive Scheduled Pi-Lite Digest Reports into your active Antigravity 2.0 orchestration layer schedules.

---

## 🛠️ Scheduling Philosophy
Pi-Lite operates strictly as a **passive observability and diagnostic telemetry engine**. It does not run background daemon processes or enforce architectural rules directly. Instead, periodic execution is delegated entirely to the scheduling mechanisms of your orchestrator (Antigravity).

---

## 🗓️ Configuration Examples

Below are the task configuration templates you can inject into your `.agents/workflows/` or orchestrator crontab to automate report generation.

### 1. Daily Health Digest (Cron or Antigravity Trigger)
Run this at the end of the day or every morning to get a complete dashboard telemetry, feedback state, and stale-script health snapshot.

```yaml
# Example Antigravity 2.0 schedule block
task: pi_lite_daily_digest
schedule: "0 22 * * *"  # Daily at 10:00 PM UTC
description: "Generate the passive codebase health, feedback, and telemetry daily digest."
steps:
  - name: Run Daily Health Digest
    run: |
      make -C /home/kuldeep/Desktop/code/pi_lite digest-daily
  - name: Notify Team / Log Event
    run: |
      echo "Daily Pi-Lite Digest successfully populated inside .pi_lite/reports/daily_health_digest.md"
```

### 2. Weekly Architecture & Schema Drift Digest
Run this every weekend or before weekly syncs to catch API contract drift (OpenAPI), microservice topology updates, and long-term platform trends.

```yaml
# Example Antigravity 2.0 schedule block
task: pi_lite_weekly_digest
schedule: "0 8 * * 6"  # Every Saturday at 8:00 AM UTC
description: "Scan microservice boundaries, detect OpenAPI schema drift, and map multi-repo status."
steps:
  - name: Run Weekly Architecture Digest
    run: |
      make -C /home/kuldeep/Desktop/code/pi_lite digest-weekly
  - name: Publish digest artifact
    run: |
      echo "Weekly Architecture Digest successfully generated."
```

---

## 🗃️ Output Reports Layout

Both scripts automatically generate structured Markdown and raw JSON under the active repository's `.pi_lite/reports/` path:

| Digest Type | Output Markdown Filename | Output JSON Filename |
| :--- | :--- | :--- |
| **Daily Health** | `daily_health_digest.md` | `daily_health_digest.json` |
| **Weekly Architecture** | `weekly_architecture_digest.md` | `weekly_architecture_digest.json` |

These outputs are fully compatible with your static dashboard and can be easily rendered, parsed by CI/CD check suites, or piped directly into Slack/email notifications.
