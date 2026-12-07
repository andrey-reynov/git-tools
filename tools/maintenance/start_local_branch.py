#!/usr/bin/env python3
"""Create a clean feature branch and its disposable local working branch."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import Callable

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tools.maintenance import squash_branch
from git_tools_ui.menu import select_one


class ToolError(RuntimeError):
    """Expected operator-facing error."""


def normalized_name(value: str) -> str:
    name = str(value or "").strip().removeprefix("feature/")
    if name.endswith("-local"):
        name = name[: -len("-local")]
    if not name:
        raise ToolError("Feature name is required.")
    branch = f"feature/{name}"
    result = squash_branch.git(
        "check-ref-format",
        "--branch",
        branch,
        check=False,
    )
    if result.returncode:
        raise ToolError(f"Invalid feature branch name: {branch}")
    return name


def branch_exists(branch: str) -> bool:
    return squash_branch.git(
        "show-ref",
        "--verify",
        "--quiet",
        f"refs/heads/{branch}",
        check=False,
    ).returncode == 0


def create_branch_pair(name: str, base: str) -> tuple[str, str]:
    squash_branch.require_repository()
    squash_branch.require_clean_worktree()
    clean_name = normalized_name(name)
    feature = f"feature/{clean_name}"
    local = f"{feature}-local"
    if branch_exists(feature) or branch_exists(local):
        raise ToolError(
            f"Branch pair already exists. Expected both names to be free: "
            f"{feature}, {local}"
        )
    if not branch_exists(base):
        raise ToolError(f"Base branch does not exist locally: {base}")

    squash_branch.git("branch", feature, base)
    created_local = squash_branch.git(
        "switch",
        "--create",
        local,
        feature,
        check=False,
    )
    if created_local.returncode:
        squash_branch.git("branch", "--delete", feature, check=False)
        detail = created_local.stderr.decode("utf-8", errors="replace").strip()
        raise ToolError(f"Could not create local branch: {detail}")
    return feature, local


def show_error(message: str) -> None:
    print(f"\nError: {message}")
    input("Press Enter to return to the menu...")


def run_menu(
    branches: list[str],
    *,
    read_name: Callable[[str], str] = input,
) -> tuple[str, str] | None:
    name: str | None = None
    current = squash_branch.current_branch()
    base = "development" if "development" in branches else current

    while True:
        action = select_one(
            "CREATE LOCAL FEATURE WORKFLOW",
            [
                (f"Name   {name or '[not entered]'}", "name"),
                (f"From   {base or '[not selected]'}", "base"),
                ("Start", "start"),
            ],
            description=(
                "Create feature/<name> and feature/<name>-local from the "
                "selected local branch, then switch to -local."
            ),
            back_label="Exit",
        )
        if action is None:
            return None
        if action == "name":
            entered = read_name("Feature name: ").strip()
            if entered:
                try:
                    name = normalized_name(entered)
                except ToolError as exc:
                    show_error(str(exc))
            continue
        if action == "base":
            selected = squash_branch.select_branch(
                "SELECT BASE BRANCH",
                branches,
                selected=base,
            )
            if selected:
                base = selected
            continue
        if not name:
            show_error("Enter a feature name first.")
            continue
        if not base:
            show_error("Select a base branch first.")
            continue
        return create_branch_pair(name, base)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Create feature/<name> and feature/<name>-local from one local base, "
            "then switch to the local working branch."
        )
    )
    parser.add_argument("name", nargs="?", help="Feature name, with or without feature/")
    parser.add_argument("--base", help="Local base branch; defaults to development")
    return parser.parse_args()


def main() -> int:
    try:
        args = parse_args()
        if args.name or args.base:
            name = args.name or input("Feature name: ").strip()
            feature, local = create_branch_pair(
                name,
                args.base or "development",
            )
        else:
            result = run_menu(squash_branch.local_branches())
            if result is None:
                print("Cancelled. No changes were made.")
                return 0
            feature, local = result
        print(f"Created clean branch: {feature}")
        print(f"Created working branch: {local}")
        print(f"Current branch: {local}")
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode("utf-8", errors="replace").strip()
        print(f"Git command failed: {detail or exc}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.", file=sys.stderr)
        return 130
    except (ToolError, squash_branch.ToolError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
