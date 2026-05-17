use libc::{flock, LOCK_EX, LOCK_NB};
use serde::{Deserialize, Serialize};
use std::{
    fs::{File, OpenOptions},
    io::{Read, Seek, SeekFrom, Write},
    os::unix::fs::OpenOptionsExt,
    os::unix::io::AsRawFd,
    path::Path,
};

// [HYGIENE] Removed unused LOCK_PATH and TEARDOWN_FLAG constants
#[derive(Serialize, Deserialize, Debug)]
struct LockMeta {
    pid: u32,
    start_time: u64,
    bin: String,
}

pub struct LockGuard {
    _file: File, // MUST stay alive
}

impl LockGuard {
    pub fn acquire(path_str: &str) -> Result<Self, String> {
        let path = Path::new(path_str);
        let mut file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .mode(0o600)
            .open(path)
            .map_err(|e| format!("Lock open failed: {}", e))?;

        // 🔒 Acquire OS lock FIRST (Absolute Authority)
        let ret = unsafe { flock(file.as_raw_fd(), LOCK_EX | LOCK_NB) };
        if ret != 0 {
            let err = std::io::Error::last_os_error();
            return Err(format!(
                "FATAL: Another instance holds the OS lock (flock). Error: {}",
                err
            ));
        }

        // Read existing metadata
        let mut contents = String::new();
        file.read_to_string(&mut contents).ok();

        if !contents.trim().is_empty() {
            if let Ok(meta) = serde_json::from_str::<LockMeta>(&contents) {
                if is_process_alive(meta.pid, meta.start_time, &meta.bin) {
                    return Err(format!(
                        "FATAL: Substrate already active (PID: {}, Bin: {})",
                        meta.pid, meta.bin
                    ));
                }
            }
        }

        // Write fresh metadata
        let my_pid = std::process::id();
        let meta = LockMeta {
            pid: my_pid,
            start_time: get_start_time(my_pid).unwrap_or(0),
            bin: std::env::current_exe()
                .ok()
                .and_then(|p| p.to_str().map(|s| s.to_string()))
                .unwrap_or_default(),
        };

        let json = serde_json::to_string(&meta).unwrap();
        file.set_len(0).ok();
        file.seek(SeekFrom::Start(0)).ok();
        file.write_all(json.as_bytes())
            .map_err(|e| format!("Lock write failed: {}", e))?;
        file.sync_all().ok();

        Ok(Self {
            _file: file,
        })
    }
}

impl Drop for LockGuard {
    fn drop(&mut self) {
        // OS automatically releases flock on close or exit.
        // We DO NOT remove the file on exit to prevent inode change race conditions,
        // ensuring that a new process cannot obtain a lock on a new inode while this one is alive.
    }
}

// ---------- helpers ----------

fn is_process_alive(pid: u32, start_time: u64, expected_bin: &str) -> bool {
    // 1. Check if PID is alive via kill(0)
    let alive = unsafe { libc::kill(pid as i32, 0) == 0 };
    if !alive {
        return false;
    }

    // 2. Check start time
    if let Some(proc_start) = get_start_time(pid) {
        if proc_start != start_time {
            return false;
        }
    } else {
        return false;
    }

    // 3. Check binary path
    if let Ok(exe) = std::fs::read_link(format!("/proc/{}/exe", pid)) {
        if let Some(exe_str) = exe.to_str() {
            return exe_str == expected_bin;
        }
    }

    false
}

fn get_start_time(pid: u32) -> Option<u64> {
    let stat = std::fs::read_to_string(format!("/proc/{}/stat", pid)).ok()?;

    // Robust parsing: Find the last ')' to skip the process name
    let last_paren = stat.rfind(')')?;
    let rest = &stat[last_paren + 1..];
    let parts: Vec<&str> = rest.split_whitespace().collect();

    // Field 22 (starttime) is at index 19 of the 'rest' string (since we skipped pid and comm)
    // Actually, in /proc/<pid>/stat:
    // 1: pid
    // 2: comm (in parens)
    // 3: state
    // ...
    // 22: starttime
    // So if we skip 1 and 2, index 19 is the 22nd field.
    parts.get(19)?.parse().ok()
}
