# Browser Verification Checklist: Pi-Lite Telemetry Dashboard

This document details the step-by-step checklist to verify the Pi-Lite Telemetry Dashboard visually and interactively using manual or automated browser tooling.

---

## 📋 Verification Checklist

### 1. Dashboard Load & Setup
- `[x]` Open `http://localhost:8765` in a browser.
- `[x]` Verify page title is `"Pi Lite - Telemetry Dashboard"`.
- `[x]` Verify the top navigation bar displays the current project name (e.g. `option-chain-app` or custom config name).

### 2. Multi-Repo Project Cards
- `[x]` Locate the **Project Context** or **Repository Status** panel.
- `[x]` Verify all configured repositories (e.g., `option-chain-app`, `pi_lite`) are displayed.
- `[x]` Confirm that their Git Branch names, HEAD SHA hashes, and Clean/Dirty states render accurately.

### 3. Tool Cards & Telemetry
- `[x]` Locate the **Telemetry Logs** or **Tool Usage** section.
- `[x]` Check that all tool cards (e.g. `inspect_file`, `analyze_impact`, `check_architecture`, `scan_stale_scripts`) are present.
- `[x]` Test the **Telemetry Filter** controls:
  - `[x]` Click **All** — validates that both live and backfilled telemetry totals are aggregated.
  - `[x]` Click **Live Only** — confirms estimated latency tags disappear and only live latency numbers are displayed.
  - `[x]` Click **Backfill Only** — verifies that latency is marked as `estimated` or `unavailable` and backfilled items are listed.

### 4. Stale Script Detector Panel
- `[x]` Locate the **Stale Scripts** panel.
- `[x]` Verify that stale database alerts, outdated modules, or loop-contention async warnings are highlighted clearly.

### 5. Feedback Lifecycle Groups
- `[x]` Locate the **Agent Feedback** panel.
- `[x]` Verify that entries are grouped under: `Open`, `In Progress`, `Rejected`, and `Done` states.
- `[x]` Check that the **Rejected** and **Done** sections are collapsed by default to avoid clutter.
- `[x]` Click to expand those sections and ensure they display their contents correctly.

---

## 📸 Capture Screenshot
- `[x]` Take a high-resolution screenshot of the dashboard's primary viewport.
- `[x]` Save the screenshot to the artifacts directory as `dashboard_verification.png`.
