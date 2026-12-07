#!/usr/bin/env python3
"""Menu and subcommand launcher for guarded Git maintenance operations."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from git_tools_ui.menu import MenuInfo, MenuSeparator, select_one  # noqa: E402


OPERATIONS = {
    "start-local": (
        "Create clean feature and local working branches",
        ROOT_DIR / "tools" / "maintenance" / "start_local_branch.py",
    ),
    "publish-local": (
        "Squash, publish, and merge a local working branch",
        ROOT_DIR / "tools" / "maintenance" / "publish_local_branch.py",
    ),
    "squash": (
        "Squash branch snapshot",
        ROOT_DIR / "tools" / "maintenance" / "squash_branch.py",
    ),
    "remove-file": (
        "Remove file from current branch history",
        ROOT_DIR / "tools" / "maintenance" / "remove_file_from_branch_history.py",
    ),
    "remove-line": (
        "Remove exact line from one file's history",
        ROOT_DIR / "tools" / "maintenance" / "remove_line_from_file_history.py",
    ),
}


def run_operation(name: str, arguments: list[str]) -> int:
    try:
        _label, script = OPERATIONS[name]
    except KeyError as exc:
        available = ", ".join(OPERATIONS)
        raise ValueError(f"Unknown operation {name!r}. Available: {available}") from exc
    return subprocess.run([sys.executable, str(script), *arguments]).returncode


def run_menu() -> int:
    rows: list[tuple[str, str] | MenuSeparator | MenuInfo] = [
        MenuInfo("Guarded local Git operations. Only publish-local pushes, after confirmation."),
        MenuSeparator(),
        *((label, name) for name, (label, _script) in OPERATIONS.items()),
    ]
    selected = select_one(
        "GIT TOOLS",
        rows,
        description="Select an operation. Destructive actions require confirmation.",
        back_label="Exit",
    )
    if selected is None:
        print("Cancelled. No changes were made.")
        return 0
    return run_operation(selected, [])


def usage() -> str:
    commands = "\n".join(
        f"  {name:<12} {label}" for name, (label, _script) in OPERATIONS.items()
    )
    return (
        "Usage:\n"
        "  python3 tools/maintenance/git_tools.py                 # interactive menu\n"
        "  python3 tools/maintenance/git_tools.py <command> [operation arguments]\n\n"
        f"Commands:\n{commands}\n\n"
        "Use '<command> --help' for operation-specific flags."
    )


def main() -> int:
    arguments = sys.argv[1:]
    if not arguments:
        return run_menu()
    if arguments[0] in {"-h", "--help"}:
        print(usage())
        return 0
    try:
        return run_operation(arguments[0], arguments[1:])
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        print(usage(), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
