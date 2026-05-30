# Troubleshooting: Antigravity IDE Shutdown Freeze

This document outlines the symptoms, root cause, and verified mitigation for system-wide desktop freezes experienced when closing the Antigravity IDE on Linux systems.

---

## Symptoms

If you are experiencing this issue, you will observe the following behavior:
- **System Freeze on Exit:** The entire desktop environment (mouse pointer, UI rendering, active windows) freezes for 10–60 seconds immediately after closing the Antigravity IDE.
- **Disk Write I/O Spike:** System monitors or disk activity LEDs show a massive, sustained burst of write operations.
- **Leftover Processes:** The system remains frozen until you manually terminate a lingering `antigravity-ide` or `systemd-coredump` process in the System Monitor (or via terminal).
- **Crashpad/Dmp Files:** Chromium-style crash reports (`.dmp` and `.meta` files) appear in `~/.config/Antigravity IDE/Crashpad/pending/`.

---

## Architectural Root Cause

The issue is **not** caused by Pi-Lite substrate operations, database writes, or status telemetry. Instead, it is a cascading failure across the IDE and OS layers:

```
[User Closes IDE]
       │
       ▼
[Antigravity IDE Teardown]
       │
       ▼
[Chromium/Node Utility Crash] ──► (SIGSEGV/Signal 11 inside node.mojom.NodeService)
       │
       ▼
[systemd-coredump Intercept] ──► (Scans gigabytes of virtual memory allocated by Electron)
       │
       ▼
[zstd Compression & Write] ──► (High-priority CPU and disk write I/O storm)
       │
       ▼
[I/O Wait Queue Starvation] ──► (Desktop Shell/Display Server freezes waiting for disk cycles)
```

1. **The Teardown Crash:** As the Electron container tears down its resources, lingering Node worker threads attempt to access deallocated memory, causing a utility process (`node.mojom.NodeService`) to crash with a **`SIGSEGV` (Signal 11)**.
2. **The Coredump Storm:** Linux's `systemd-coredump` intercepts this crash. Because Electron processes have massive memory footprints, it must scan, serialize, and **`zstd` compress** gigabytes of memory maps.
3. **I/O Queue Saturation:** The compression and write processes run at standard or elevated priority, starving the Xorg/Wayland display server of disk I/O, resulting in a complete desktop interface freeze.
4. **Aborting the Freeze:** Killing the remaining `antigravity-ide` zombie or `systemd-coredump` process immediately aborts the active coredump write, unblocking the disk controller and restoring system responsiveness.

---

## Mitigations

To prevent your system from locking up, you need to configure `systemd-coredump` to bypass or limit disk dumps for large applications.

### Option A: Apply a Safety Limit (Highly Recommended)
This preserves standard diagnostics for lightweight system files but prevents multi-gigabyte Electron heap dumps from saturating your disk.

1. Create a clean systemd drop-in configuration directory and file:
   ```bash
   sudo mkdir -p /etc/systemd/coredump.conf.d
   echo -e "[Coredump]\nStorage=external\nProcessSizeMax=200M" | sudo tee /etc/systemd/coredump.conf.d/custom.conf
   ```
2. Reload systemd daemon to apply immediately:
   ```bash
   sudo systemctl daemon-reload
   ```

### Option B: Disable Core Dump Storage entirely
Ideal for developer machines where local application coredumps are not needed.

1. Add the following config to your drop-in file:
   ```bash
   sudo mkdir -p /etc/systemd/coredump.conf.d
   echo -e "[Coredump]\nStorage=none\nProcessSizeMax=0" | sudo tee /etc/systemd/coredump.conf.d/custom.conf
   ```
2. Reload the daemon:
   ```bash
   sudo systemctl daemon-reload
   ```

> [!TIP]
> **Reclaim Disk Space:** You can safely delete any heavy coredump files left over from past crashes using:
> ```bash
> sudo rm -f /var/lib/systemd/coredump/core.antigravity-ide*
> ```

---

## Verification

After applying either mitigation, verify that your settings are recognized by systemd:

```bash
systemd-analyze cat-config systemd/coredump.conf | grep -A 3 "\[Coredump\]"
```

You should see your overrides (`Storage` and `ProcessSizeMax`) actively overriding default system values at the bottom of the config dump.
