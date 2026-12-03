#!/usr/bin/env python3
"""Canonical E2E test runner for DeckTherm ASTM (Mode 0 vs Mode 1 fail-closed)."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent.parent
FALLBACK_PYTHON = "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3"
SCRATCH_ROOT = Path.home() / ".gemini" / "antigravity" / "scratch" / "teamwork_tmp" / "decktherm_e2e_runner"

TIER_FILES = {
    "1": ["test_tier1_pipeline.py", "test_tier1_web_gtm.py"],
    "2": ["test_tier2_pipeline.py", "test_tier2_web_gtm.py"],
    "3": ["test_tier3_pairwise.py"],
    "4": ["test_tier4_scenarios.py"],
    "5": ["test_tier5_adversarial.py"],
}


def select_python() -> str:
    venv_py = REPO_ROOT / ".venv" / "bin" / "python"
    if venv_py.is_file():
        chk = subprocess.run([str(venv_py), "-c", "import pytest"], capture_output=True)
        if chk.returncode == 0:
            return str(venv_py)
    if Path(FALLBACK_PYTHON).is_file():
        return FALLBACK_PYTHON
    return sys.executable


def check_line_caps(max_lines: int = 499) -> list[tuple[str, int]]:
    violations: list[tuple[str, int]] = []
    for path in sorted(E2E_DIR.iterdir()):
        if path.is_file() and path.suffix in {".py", ".mjs", ".js", ".ts"}:
            lines = len(path.read_text(encoding="utf-8").splitlines())
            if lines > max_lines:
                violations.append((path.name, lines))
    return violations


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Run DeckTherm ASTM opaque-box E2E suite.")
    parser.add_argument("--tier", choices=["1", "2", "3", "4", "5"], help="Run only one E2E tier.")
    parser.add_argument("--collect-only", action="store_true", help="Collect tests without running.")
    args, passthrough = parser.parse_known_args(argv)

    violations = check_line_caps(499)
    if violations:
        for name, count in violations:
            print(f"LINE CAP VIOLATION: {name} has {count} lines (must be < 500)", file=sys.stderr)
        return 2

    py_bin = select_python()
    live_mode = os.environ.get("DECKTHERM_RUN_LIVE", "0") == "1"
    targets = [str(E2E_DIR / f) for f in TIER_FILES[args.tier]] if args.tier else [str(E2E_DIR)]

    run_scratch = SCRATCH_ROOT / f"pid_{os.getpid()}"
    run_scratch.mkdir(parents=True, exist_ok=True)
    basetemp = run_scratch / "basetemp"
    junit_xml = run_scratch / "junit.xml"

    cmd = [py_bin, "-m", "pytest", *targets, f"--basetemp={basetemp}", *passthrough]
    if args.collect_only:
        cmd.append("--collect-only")
    else:
        cmd.extend([f"--junitxml={junit_xml}", "-rs"])

    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        print(f"[e2e-runner] python={py_bin} DECKTHERM_RUN_LIVE={int(live_mode)} targets={targets}")
        proc = subprocess.run(cmd, cwd=str(REPO_ROOT), env=env)

        if not args.collect_only and junit_xml.is_file():
            root = ET.parse(junit_xml).getroot()
            suite = root.find(".//testsuite") if root.tag != "testsuite" else root
            if suite is not None:
                total = int(suite.attrib.get("tests", 0))
                failures = int(suite.attrib.get("failures", 0))
                errors = int(suite.attrib.get("errors", 0))
                skipped = int(suite.attrib.get("skipped", 0))
                passed = total - failures - errors - skipped
                print(
                    f"[e2e-runner] summary: total={total} passed={passed} "
                    f"skipped={skipped} failed={failures} errors={errors}"
                )
                if live_mode and skipped > 0:
                    print(
                        f"FAIL-CLOSED LIVE GATE: {skipped} skipped test(s) forbidden when DECKTHERM_RUN_LIVE=1",
                        file=sys.stderr,
                    )
                    return 1
        return proc.returncode
    finally:
        shutil.rmtree(run_scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
