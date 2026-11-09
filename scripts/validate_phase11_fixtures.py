#!/usr/bin/env python3
"""validate_phase11_fixtures.py: Language Toolchain & Compiler Validation for Phase 11 Fixtures.

Validates that fixture projects in tests/fixtures/phase11/ are genuine, syntactically valid,
and executable using available host compilers, analyzers, and test runners.
Records missing toolchains honestly as NOT_VALIDATED (TOOLCHAIN_MISSING) rather than a pass.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

PI_LITE_ROOT = Path("/home/kuldeep/Desktop/code/pi_lite")
FIXTURE_ROOT = PI_LITE_ROOT / "tests" / "fixtures" / "phase11"
REPORT_OUTPUT = PI_LITE_ROOT / "docs" / "architecture" / "phase11" / "phase11_fixture_validation_report.json"

LOCAL_TSC = PI_LITE_ROOT / "vscode_extension" / "node_modules" / "typescript" / "bin" / "tsc"


def run_cmd(cmd: list[str], cwd: Optional[Path] = None) -> tuple[int, str, str]:
    """Execute command and return (exit_code, stdout, stderr)."""
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except Exception as e:
        return 1, "", str(e)


def validate_python(fixture_dir: Path) -> dict[str, Any]:
    src_files = list((fixture_dir / "src").glob("*.py"))
    test_files = list((fixture_dir / "tests").glob("*.py"))
    cmd = ["python3", "-m", "py_compile"] + [str(f) for f in src_files + test_files]
    code, stdout, stderr = run_cmd(cmd)
    return {
        "status": "VALIDATED_PASSED" if code == 0 else "VALIDATION_FAILED",
        "toolchain": "python3 (py_compile)",
        "command": " ".join(cmd[:4]) + " ...",
        "exit_code": code,
        "error": stderr if code != 0 else None,
    }


def validate_rust(fixture_dir: Path) -> dict[str, Any]:
    if not shutil.which("cargo"):
        return {"status": "NOT_VALIDATED", "reason": "TOOLCHAIN_MISSING: cargo", "toolchain": "cargo"}
    cmd_check = ["cargo", "check", "--manifest-path", str(fixture_dir / "Cargo.toml")]
    code_c, out_c, err_c = run_cmd(cmd_check)
    if code_c != 0:
        return {"status": "VALIDATION_FAILED", "toolchain": "cargo check", "error": err_c}
    cmd_test = ["cargo", "test", "--manifest-path", str(fixture_dir / "Cargo.toml")]
    code_t, out_t, err_t = run_cmd(cmd_test)
    # Clean build artifacts
    run_cmd(["cargo", "clean", "--manifest-path", str(fixture_dir / "Cargo.toml")])
    return {
        "status": "VALIDATED_PASSED" if code_t == 0 else "VALIDATION_FAILED",
        "toolchain": "cargo (check & test)",
        "command": "cargo check && cargo test",
        "exit_code": code_t,
        "error": err_t if code_t != 0 else None,
    }


def validate_go(fixture_dir: Path) -> dict[str, Any]:
    go_bin = shutil.which("go") or "/home/kuldeep/.local/bin/go"
    if not os.path.isfile(go_bin):
        return {"status": "NOT_VALIDATED", "reason": "TOOLCHAIN_MISSING: go", "toolchain": "go"}
    cmd = [go_bin, "test", "./..."]
    code, stdout, stderr = run_cmd(cmd, cwd=fixture_dir)
    return {
        "status": "VALIDATED_PASSED" if code == 0 else "VALIDATION_FAILED",
        "toolchain": "go (test ./...)",
        "command": "go test ./...",
        "exit_code": code,
        "error": stderr if code != 0 else None,
    }


def validate_javascript(fixture_dir: Path) -> dict[str, Any]:
    if not shutil.which("node"):
        return {"status": "NOT_VALIDATED", "reason": "TOOLCHAIN_MISSING: node", "toolchain": "node"}
    test_files = list((fixture_dir / "test").glob("*.test.js"))
    cmd = ["node", "--test"] + [str(f) for f in test_files]
    code, stdout, stderr = run_cmd(cmd)
    return {
        "status": "VALIDATED_PASSED" if code == 0 else "VALIDATION_FAILED",
        "toolchain": "node (--test)",
        "command": "node --test ...",
        "exit_code": code,
        "error": stderr if code != 0 else None,
    }


def validate_typescript(fixture_dir: Path) -> dict[str, Any]:
    tsc_bin = str(LOCAL_TSC) if LOCAL_TSC.is_file() else shutil.which("tsc")
    if not tsc_bin:
        return {"status": "NOT_VALIDATED", "reason": "TOOLCHAIN_MISSING: tsc", "toolchain": "tsc"}
    tsconfig = fixture_dir / "tsconfig.json"
    cmd = [tsc_bin, "--noEmit", "-p", str(tsconfig)]
    code, stdout, stderr = run_cmd(cmd)
    return {
        "status": "VALIDATED_PASSED" if code == 0 else "VALIDATION_FAILED",
        "toolchain": "tsc (--noEmit)",
        "command": f"tsc --noEmit -p {tsconfig.name}",
        "exit_code": code,
        "error": (stdout + "\n" + stderr).strip() if code != 0 else None,
    }


def validate_java(fixture_dir: Path) -> dict[str, Any]:
    javac_bin = shutil.which("javac") or "/home/kuldeep/.local/bin/javac"
    if not os.path.isfile(javac_bin):
        return {"status": "NOT_VALIDATED", "reason": "TOOLCHAIN_MISSING: javac", "toolchain": "javac"}
    src_files = list((fixture_dir / "src").glob("**/*.java"))
    tmp_out = Path("/tmp/java_fixture_val")
    tmp_out.mkdir(parents=True, exist_ok=True)
    cmd = [javac_bin, "-d", str(tmp_out)] + [str(f) for f in src_files]
    code, stdout, stderr = run_cmd(cmd)
    shutil.rmtree(tmp_out, ignore_errors=True)
    return {
        "status": "VALIDATED_PASSED" if code == 0 else "VALIDATION_FAILED",
        "toolchain": "javac",
        "command": "javac -d <tmp> src/**/*.java",
        "exit_code": code,
        "error": stderr if code != 0 else None,
    }


def validate_php(fixture_dir: Path) -> dict[str, Any]:
    php_bin = shutil.which("php")
    docker_bin = shutil.which("docker")
    src_files = list((fixture_dir / "src").glob("**/*.php")) + list((fixture_dir / "tests").glob("**/*.php"))
    errors = []

    if php_bin:
        for f in src_files:
            code, out, err = run_cmd(["php", "-l", str(f)])
            if code != 0:
                errors.append(f"{f.name}: {err or out}")
        return {
            "status": "VALIDATED_PASSED" if not errors else "VALIDATION_FAILED",
            "toolchain": "php (-l lint)",
            "command": "php -l <files>",
            "exit_code": 0 if not errors else 1,
            "error": "\n".join(errors) if errors else None,
        }
    elif docker_bin:
        # Fall back to isolated official container
        for f in src_files:
            rel = f.relative_to(PI_LITE_ROOT).as_posix()
            cmd = ["docker", "run", "--rm", "-v", f"{PI_LITE_ROOT}:/workspace", "-w", "/workspace", "php:8.3-cli", "php", "-l", rel]
            code, out, err = run_cmd(cmd)
            if code != 0:
                errors.append(f"{f.name}: {err or out}")
        return {
            "status": "VALIDATED_PASSED" if not errors else "VALIDATION_FAILED",
            "toolchain": "docker php:8.3-cli (-l lint)",
            "command": "docker run ... php:8.3-cli php -l <files>",
            "exit_code": 0 if not errors else 1,
            "error": "\n".join(errors) if errors else None,
        }
    else:
        return {"status": "NOT_VALIDATED", "reason": "TOOLCHAIN_MISSING: php", "toolchain": "php"}


def validate_dart(fixture_dir: Path) -> dict[str, Any]:
    dart_bin = shutil.which("dart") or "/home/kuldeep/.local/bin/dart"
    if not os.path.isfile(dart_bin):
        return {"status": "NOT_VALIDATED", "reason": "TOOLCHAIN_MISSING: dart", "toolchain": "dart"}
    cmd = [dart_bin, "analyze", str(fixture_dir / "lib")]
    code, stdout, stderr = run_cmd(cmd)
    return {
        "status": "VALIDATED_PASSED" if code == 0 else "VALIDATION_FAILED",
        "toolchain": "dart analyze",
        "command": "dart analyze lib/",
        "exit_code": code,
        "error": (stdout + "\n" + stderr).strip() if code != 0 else None,
    }


def validate_kotlin(fixture_dir: Path) -> dict[str, Any]:
    kotlinc_bin = shutil.which("kotlinc")
    if not kotlinc_bin:
        return {"status": "NOT_VALIDATED", "reason": "TOOLCHAIN_MISSING: kotlinc", "toolchain": "kotlinc"}
    src_files = list((fixture_dir / "src").glob("**/*.kt"))
    tmp_out = Path("/tmp/kt_fixture_val")
    tmp_out.mkdir(parents=True, exist_ok=True)
    cmd = [kotlinc_bin, "-d", str(tmp_out)] + [str(f) for f in src_files]
    code, stdout, stderr = run_cmd(cmd)
    shutil.rmtree(tmp_out, ignore_errors=True)
    return {
        "status": "VALIDATED_PASSED" if code == 0 else "VALIDATION_FAILED",
        "toolchain": "kotlinc",
        "command": "kotlinc -d <tmp> src/**/*.kt",
        "exit_code": code,
        "error": stderr if code != 0 else None,
    }


def validate_csharp(fixture_dir: Path) -> dict[str, Any]:
    dotnet_bin = shutil.which("dotnet")
    if not dotnet_bin:
        return {"status": "NOT_VALIDATED", "reason": "TOOLCHAIN_MISSING: dotnet", "toolchain": "dotnet"}
    cmd = [dotnet_bin, "build", str(fixture_dir / "Phase11Fixture.csproj")]
    code, stdout, stderr = run_cmd(cmd)
    return {
        "status": "VALIDATED_PASSED" if code == 0 else "VALIDATION_FAILED",
        "toolchain": "dotnet build",
        "command": "dotnet build Phase11Fixture.csproj",
        "exit_code": code,
        "error": stderr if code != 0 else None,
    }


def validate_cpp(fixture_dir: Path) -> dict[str, Any]:
    cxx = shutil.which("g++") or shutil.which("clang++")
    if not cxx:
        return {"status": "NOT_VALIDATED", "reason": "TOOLCHAIN_MISSING: g++/clang++", "toolchain": "g++"}
    inc = str(fixture_dir / "include")
    srcs = list((fixture_dir / "src").glob("*.cpp"))
    tests = list((fixture_dir / "tests").glob("*.cpp"))
    tmp_bin = Path("/tmp/cpp_val_bin")
    cmd = [cxx, "-std=c++17", f"-I{inc}"] + [str(f) for f in srcs + tests] + ["-o", str(tmp_bin)]
    code_c, out_c, err_c = run_cmd(cmd)
    if code_c != 0:
        return {"status": "VALIDATION_FAILED", "toolchain": f"{cxx} (compile)", "error": err_c}
    code_r, out_r, err_r = run_cmd([str(tmp_bin)])
    tmp_bin.unlink(missing_ok=True)
    return {
        "status": "VALIDATED_PASSED" if code_r == 0 else "VALIDATION_FAILED",
        "toolchain": f"{cxx} (-std=c++17 & test run)",
        "command": f"{cxx} -std=c++17 -Iinclude src/*.cpp tests/*.cpp",
        "exit_code": code_r,
        "error": err_r if code_r != 0 else None,
    }


VALIDATORS = {
    "python": validate_python,
    "rust": validate_rust,
    "go": validate_go,
    "javascript": validate_javascript,
    "typescript": validate_typescript,
    "java": validate_java,
    "php": validate_php,
    "dart_flutter": validate_dart,
    "kotlin": validate_kotlin,
    "csharp": validate_csharp,
    "cpp": validate_cpp,
}


def run_all_validations() -> dict[str, Any]:
    results = {}
    for lang, validator_fn in VALIDATORS.items():
        fixture_path = FIXTURE_ROOT / lang
        if not fixture_path.is_dir():
            results[lang] = {"status": "FIXTURE_DIR_MISSING", "path": str(fixture_path)}
            continue
        t0 = time.perf_counter()
        res = validator_fn(fixture_path)
        res["duration_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        results[lang] = res

    report = {
        "milestone": "Phase 11A.2 — Multi-Language Fixture Toolchain Validation",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "summary": {
            "total_fixtures": len(results),
            "validated_passed": sum(1 for r in results.values() if r.get("status") == "VALIDATED_PASSED"),
            "toolchain_missing": sum(1 for r in results.values() if r.get("status") == "NOT_VALIDATED"),
            "validation_failed": sum(1 for r in results.values() if r.get("status") == "VALIDATION_FAILED"),
        },
        "fixtures": results,
    }

    REPORT_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with open(REPORT_OUTPUT, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    return report


def print_validation_table(report: dict[str, Any]) -> None:
    print("\n" + "=" * 90)
    print(f"{'ECOSYSTEM':<16} | {'STATUS':<22} | {'TOOLCHAIN / CHECK':<30} | {'DURATION'}")
    print("-" * 90)
    for lang, res in sorted(report["fixtures"].items()):
        status = res.get("status", "UNKNOWN")
        if status == "NOT_VALIDATED":
            status_str = f"NOT_VALIDATED (NO_BIN)"
            toolchain = res.get("reason", "TOOLCHAIN_MISSING")
        elif status == "VALIDATED_PASSED":
            status_str = "VALIDATED_PASSED"
            toolchain = res.get("toolchain", "OK")
        else:
            status_str = "FAILED"
            toolchain = res.get("error", "Error")[:28]

        dur = f"{res.get('duration_ms', 0):.1f} ms"
        print(f"{lang:<16} | {status_str:<22} | {toolchain:<30} | {dur}")
    print("=" * 90)
    s = report["summary"]
    print(f"Summary: {s['validated_passed']}/{s['total_fixtures']} validated & passed, {s['toolchain_missing']} toolchain missing (recorded honestly as not validated), {s['validation_failed']} failed.\n")


def main() -> int:
    report = run_all_validations()
    print_validation_table(report)
    print(f"Report written to: {REPORT_OUTPUT}")
    if report["summary"]["validation_failed"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

