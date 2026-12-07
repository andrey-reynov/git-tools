#!/usr/bin/env python3
"""Remove one exact line from one file throughout the current branch history."""

from __future__ import annotations

import argparse
import getpass
import os
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tools.maintenance.remove_file_from_branch_history import (
    ToolError,
    current_branch,
    git,
    git_text,
    normalize_repo_path,
    repository_root,
    require_clean_worktree,
    require_file_and_history,
    require_filter_repo,
)


FILE_INFO_CALLBACK = r"""
target = os.environ["AUTOTRIVY_GIT_TOOLS_TARGET"].encode("utf-8")
if filename == target:
    with open(os.environ["AUTOTRIVY_GIT_TOOLS_NEEDLE"], "rb") as handle:
        needle = handle.read()
    contents = value.get_contents_by_identifier(blob_id)
    filtered = b"".join(
        line for line in contents.splitlines(keepends=True)
        if line.rstrip(b"\r\n") != needle
    )
    if filtered != contents:
        blob_id = value.insert_file_with_contents(filtered)
return (filename, mode, blob_id)
""".strip()


def normalize_line(value: str) -> bytes:
    line = value.rstrip("\r\n")
    if not line:
        raise ToolError("The exact line must not be empty.")
    if "\n" in line or "\r" in line:
        raise ToolError("Enter exactly one line without newline characters.")
    return line.encode("utf-8")


def remove_exact_line(contents: bytes, needle: bytes) -> bytes:
    return b"".join(
        line
        for line in contents.splitlines(keepends=True)
        if line.rstrip(b"\r\n") != needle
    )


def historical_blobs(branch: str, repo_path: str) -> list[bytes]:
    commits = git_text("log", "--format=%H", branch, "--", repo_path).splitlines()
    blobs: list[bytes] = []
    seen: set[str] = set()
    for commit in commits:
        result = git("show", f"{commit}:{repo_path}", check=False)
        if result.returncode:
            continue
        blob_hash = git_text("rev-parse", f"{commit}:{repo_path}")
        if blob_hash in seen:
            continue
        seen.add(blob_hash)
        blobs.append(result.stdout)
    return blobs


def count_matching_blobs(branch: str, repo_path: str, needle: bytes) -> int:
    return sum(
        remove_exact_line(contents, needle) != contents
        for contents in historical_blobs(branch, repo_path)
    )


def filter_command(branch: str) -> list[str]:
    return [
        "git-filter-repo",
        "--force",
        "--partial",
        "--file-info-callback",
        FILE_INFO_CALLBACK,
        "--refs",
        f"refs/heads/{branch}",
    ]


def add_local_ignore_rule(git_dir: Path, rule: str) -> None:
    exclude_path = git_dir / "info" / "exclude"
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    existing = (
        exclude_path.read_text(encoding="utf-8").splitlines()
        if exclude_path.exists()
        else []
    )
    if rule in existing:
        return
    with exclude_path.open("a", encoding="utf-8") as handle:
        if exclude_path.stat().st_size:
            handle.write("\n")
        handle.write(f"# Rule preserved locally after .gitignore history cleanup\n{rule}\n")


def rewrite(
    branch: str,
    repo_path: str,
    needle: bytes,
    root: Path,
    *,
    keep_ignore_local: bool = False,
) -> tuple[str, str]:
    require_clean_worktree()
    require_filter_repo()
    require_file_and_history(root, branch, repo_path)
    old_head = git_text("rev-parse", branch)

    with tempfile.NamedTemporaryFile(
        prefix="git-tools-line-",
        delete=False,
    ) as handle:
        needle_path = Path(handle.name)
        handle.write(needle)
    os.chmod(needle_path, 0o600)
    environment = os.environ.copy()
    environment["AUTOTRIVY_GIT_TOOLS_TARGET"] = repo_path
    environment["AUTOTRIVY_GIT_TOOLS_NEEDLE"] = str(needle_path)
    try:
        result = subprocess.run(
            filter_command(branch),
            cwd=root,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise ToolError(f"git-filter-repo failed: {detail or 'unknown error'}")
    finally:
        needle_path.unlink(missing_ok=True)

    new_head = git_text("rev-parse", branch)
    if count_matching_blobs(branch, repo_path, needle):
        raise ToolError("Verification failed: the exact line remains in branch history.")
    if keep_ignore_local:
        git_dir = Path(git_text("rev-parse", "--absolute-git-dir"))
        add_local_ignore_rule(git_dir, needle.decode("utf-8"))
    return old_head, new_head


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Remove one exact complete line from one file in every version "
            "reachable from the current local branch."
        )
    )
    parser.add_argument("path", nargs="?", help="Repository-relative text file")
    parser.add_argument(
        "--text",
        help=(
            "Exact line to remove; omit to enter it privately at the prompt. "
            "Using this flag may save the text in shell history."
        ),
    )
    parser.add_argument("--branch", help="Current local branch (safety assertion)")
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip the CLEAN LINE HISTORY confirmation prompt",
    )
    parser.add_argument(
        "--keep-ignore-local",
        action="store_true",
        help=(
            "When cleaning the root .gitignore, copy the removed rule to "
            ".git/info/exclude"
        ),
    )
    return parser.parse_args()


def main() -> int:
    try:
        args = parse_args()
        root = repository_root()
        os.chdir(root)
        branch = current_branch()
        if args.branch and args.branch != branch:
            raise ToolError(
                f"Checked-out branch is {branch!r}, not requested branch {args.branch!r}."
            )
        repo_path = normalize_repo_path(
            args.path or input("Repository-relative text file: ")
        )
        raw_line = (
            args.text
            if args.text is not None
            else getpass.getpass("Exact line to remove (input hidden): ")
        )
        needle = normalize_line(raw_line)
        require_clean_worktree()
        file_path = require_file_and_history(root, branch, repo_path)
        if b"\0" in file_path.read_bytes():
            raise ToolError(f"Binary files are unsupported: {repo_path}")
        matching_blobs = count_matching_blobs(branch, repo_path, needle)
        if not matching_blobs:
            raise ToolError("The exact line was not found in this file's branch history.")
        if args.keep_ignore_local and repo_path != ".gitignore":
            raise ToolError("--keep-ignore-local is supported only for the root .gitignore.")
        keep_ignore_local = args.keep_ignore_local
        if repo_path == ".gitignore" and not args.keep_ignore_local:
            answer = input(
                "Keep the removed ignore rule locally in .git/info/exclude? [y/N]: "
            )
            keep_ignore_local = answer.strip().lower() in {"y", "yes"}

        print(f"Branch          : {branch}")
        print(f"File            : {repo_path}")
        print(f"Historical blobs: {matching_blobs} containing the exact line")
        print("The line itself is intentionally not echoed.")
        print("Push is not performed. Other refs and files are not rewritten intentionally.")
        if (
            not args.yes
            and input("Type CLEAN LINE HISTORY to continue: ").strip()
            != "CLEAN LINE HISTORY"
        ):
            raise ToolError("Cancelled. No changes were made.")

        old_head, new_head = rewrite(
            branch,
            repo_path,
            needle,
            root,
            keep_ignore_local=keep_ignore_local,
        )
        print("\nDone.")
        print(f"Old HEAD: {old_head}")
        print(f"New HEAD: {new_head}")
        print("The exact line was removed from the selected file's branch history.")
        if keep_ignore_local:
            print("The removed .gitignore rule was preserved in .git/info/exclude.")
        print("Existing Git hooks and core.hooksPath were not changed.")
        print("Review the rewritten log and diff before any force push or squash transfer.")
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
