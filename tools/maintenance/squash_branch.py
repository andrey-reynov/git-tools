#!/usr/bin/env python3
"""Copy one branch snapshot onto another without merging branch history."""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from git_tools_ui.menu import MenuInfo, MenuSeparator, select_one  # noqa: E402


class ToolError(RuntimeError):
    """Expected operator-facing error."""


def git(
    *args: str,
    input_data: bytes | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        input=input_data,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=check,
    )


def git_text(*args: str) -> str:
    result = git(*args)
    return result.stdout.decode("utf-8", errors="replace").strip()


def local_branches() -> list[str]:
    output = git_text(
        "for-each-ref",
        "--format=%(refname:short)",
        "--sort=refname",
        "refs/heads/",
    )
    return [line for line in output.splitlines() if line]


def current_branch() -> str | None:
    result = git("symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    if result.returncode:
        return None
    return result.stdout.decode("utf-8", errors="replace").strip() or None


def require_repository() -> None:
    if git_text("rev-parse", "--is-inside-work-tree") != "true":
        raise ToolError("Run this tool inside a Git repository.")


def require_clean_worktree() -> None:
    if git_text("status", "--porcelain"):
        raise ToolError(
            "The worktree is not clean. Commit or stash the current changes first."
        )


def suggest_target(source: str | None, branches: list[str]) -> str | None:
    if source and source.endswith("-local"):
        candidate = source[: -len("-local")]
        if candidate in branches:
            return candidate
    return None


def select_branch(
    title: str,
    branches: list[str],
    *,
    selected: str | None,
    excluded: set[str] | None = None,
) -> str | None:
    available = [branch for branch in branches if branch not in (excluded or set())]
    items = [
        (f"{branch}{'  [selected]' if branch == selected else ''}", branch)
        for branch in available
    ]
    return select_one(
        title,
        items,
        description="Select a local branch.",
        back_label="Back",
    )


def endpoint_patch(target: str, source: str) -> bytes:
    return git("diff", "--binary", "--full-index", target, source).stdout


def diff_stat(target: str, source: str) -> str:
    result = git("diff", "--stat", "--stat-count=12", target, source)
    return result.stdout.decode("utf-8", errors="replace").strip()


def confirm_transfer(source: str, target: str, stat: str) -> bool:
    rows: list[tuple[str, bool] | MenuSeparator | MenuInfo] = [
        MenuInfo(f"From: {source}"),
        MenuInfo(f"To  : {target}"),
        MenuSeparator(),
    ]
    if stat:
        rows.extend(MenuInfo(line) for line in stat.splitlines())
    else:
        rows.append(MenuInfo("No differences."))
    rows.extend(
        [
            MenuSeparator(),
            ("Continue", True),
        ]
    )
    return (
        select_one(
            "CONFIRM SQUASH TRANSFER",
            rows,
            description=(
                "The target tracked tree will be changed to match the source. "
                "Source history will not be merged."
            ),
            back_label="Back",
        )
        is True
    )


@dataclass(frozen=True)
class TransferResult:
    source: str
    target: str
    committed: bool


def apply_transfer(source: str, target: str, message: str) -> TransferResult:
    require_clean_worktree()
    patch = endpoint_patch(target, source)
    if not patch:
        raise ToolError("The source and target branch trees are already identical.")

    git("switch", target)
    applied = git("apply", "--index", "--binary", "-", input_data=patch, check=False)
    if applied.returncode:
        detail = applied.stderr.decode("utf-8", errors="replace").strip()
        raise ToolError(f"Could not apply the source snapshot: {detail}")

    clean_message = message.strip()
    if not clean_message:
        return TransferResult(source, target, committed=False)

    committed = git("commit", "-m", clean_message, check=False)
    sys.stdout.write(committed.stdout.decode("utf-8", errors="replace"))
    sys.stderr.write(committed.stderr.decode("utf-8", errors="replace"))
    if committed.returncode:
        raise ToolError(
            "Commit failed. The transferred changes remain staged on the target branch."
        )
    return TransferResult(source, target, committed=True)


def validate_selection(
    source: str | None,
    target: str | None,
    branches: list[str],
) -> tuple[str, str]:
    if not source:
        raise ToolError("Select a From branch first.")
    if not target:
        raise ToolError("Select a To branch first.")
    if source not in branches:
        raise ToolError(f"From branch does not exist locally: {source}")
    if target not in branches:
        raise ToolError(f"To branch does not exist locally: {target}")
    if source == target:
        raise ToolError("From and To must be different branches.")
    return source, target


def show_error(message: str) -> None:
    print(f"\nError: {message}")
    input("Press Enter to return to the menu...")


def run_menu(branches: list[str]) -> TransferResult | None:
    source = current_branch()
    target = suggest_target(source, branches)

    while True:
        action = select_one(
            "SQUASH BRANCH TRANSFER",
            [
                (f"From   {source or '[not selected]'}", "from"),
                (f"To     {target or '[not selected]'}", "to"),
                ("Start", "start"),
            ],
            description=(
                "Transfer the complete source state as one commit, "
                "without merging its history."
            ),
            back_label="Exit",
        )
        if action is None:
            return None
        if action == "from":
            chosen = select_branch(
                "SELECT FROM BRANCH",
                branches,
                selected=source,
                excluded={target} if target else None,
            )
            if chosen:
                source = chosen
                suggested = suggest_target(source, branches)
                if suggested and suggested != source:
                    target = suggested
            continue
        if action == "to":
            chosen = select_branch(
                "SELECT TO BRANCH",
                branches,
                selected=target,
                excluded={source} if source else None,
            )
            if chosen:
                target = chosen
            continue

        try:
            selected_source, selected_target = validate_selection(
                source,
                target,
                branches,
            )
            stat = diff_stat(selected_target, selected_source)
            if not stat:
                raise ToolError(
                    "The source and target branch trees are already identical."
                )
        except ToolError as exc:
            show_error(str(exc))
            continue

        if not confirm_transfer(selected_source, selected_target, stat):
            continue

        message = input(
            "\nCommit message (leave blank to commit manually in VSCode): "
        )
        return apply_transfer(selected_source, selected_target, message)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Transfer the complete source branch state to an existing target "
            "branch without merging source history."
        )
    )
    parser.add_argument("--source", help="Existing local source branch")
    parser.add_argument("--target", help="Existing local target branch")
    parser.add_argument(
        "--message",
        default="",
        help="Commit message; omit or leave blank to keep the transfer staged",
    )
    return parser.parse_args()


def main() -> int:
    try:
        require_repository()
        require_clean_worktree()
        branches = local_branches()
        args = parse_args()

        if args.source or args.target:
            source, target = validate_selection(args.source, args.target, branches)
            stat = diff_stat(target, source)
            if not stat:
                raise ToolError(
                    "The source and target branch trees are already identical."
                )
            print(f"From: {source}")
            print(f"To  : {target}")
            print(stat)
            if input("Type APPLY to continue: ").strip() != "APPLY":
                raise ToolError("Cancelled. No changes were made.")
            result = apply_transfer(source, target, args.message)
        else:
            result = run_menu(branches)

        if result is None:
            print("Cancelled. No changes were made.")
        elif result.committed:
            print(
                f"\nDone: {result.source} -> {result.target} as one local commit."
            )
            print("Push the target branch separately when ready.")
        else:
            print(f"\nPrepared: {result.source} -> {result.target}.")
            print("All transferred changes are staged on the target branch.")
            print("Review and commit them with VSCode or Git, then push separately.")
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode("utf-8", errors="replace").strip()
        print(f"Git command failed: {detail or exc}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.", file=sys.stderr)
        return 130
    except ToolError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
