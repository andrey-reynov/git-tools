#!/usr/bin/env python3
"""Remove one file from the current branch history and keep a local copy."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath


class ToolError(RuntimeError):
    """Expected operator-facing error."""


SAFE_PATH = re.compile(r"[A-Za-z0-9._/-]+")


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=check,
    )


def git_text(*args: str) -> str:
    return git(*args).stdout.decode("utf-8", errors="replace").strip()


def repository_root() -> Path:
    try:
        return Path(git_text("rev-parse", "--show-toplevel")).resolve()
    except subprocess.CalledProcessError as exc:
        raise ToolError("Run this tool inside a Git repository.") from exc


def current_branch() -> str:
    result = git("symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    branch = result.stdout.decode("utf-8", errors="replace").strip()
    if result.returncode or not branch:
        raise ToolError("A local branch must be checked out; detached HEAD is unsupported.")
    return branch


def normalize_repo_path(value: str) -> str:
    candidate = value.strip().replace("\\", "/")
    path = PurePosixPath(candidate)
    if (
        not candidate
        or path.is_absolute()
        or candidate.endswith("/")
        or any(part in {"", ".", ".."} for part in path.parts)
        or path.parts[0] == ".git"
        or not SAFE_PATH.fullmatch(candidate)
    ):
        raise ToolError(
            "Path must be a safe repository-relative file path without '..'."
        )
    return path.as_posix()


def require_clean_worktree() -> None:
    if git_text("status", "--porcelain", "--untracked-files=all"):
        raise ToolError(
            "The worktree is not clean. Commit or stash all changes before rewriting history."
        )


def require_filter_repo() -> None:
    if shutil.which("git-filter-repo") is None:
        raise ToolError(
            "git-filter-repo is required. Install it separately and ensure "
            "git-filter-repo is available on PATH."
        )


def require_file_and_history(root: Path, branch: str, repo_path: str) -> Path:
    file_path = root.joinpath(*PurePosixPath(repo_path).parts)
    if not file_path.is_file() or file_path.is_symlink():
        raise ToolError(f"Current file was not found as a regular file: {repo_path}")
    history = git("log", "-1", "--format=%H", branch, "--", repo_path)
    if not history.stdout.strip():
        raise ToolError(f"The file does not occur in branch history: {repo_path}")
    return file_path


def filter_command(branch: str, repo_path: str) -> list[str]:
    return [
        "git-filter-repo",
        "--force",
        "--partial",
        "--invert-paths",
        "--path",
        repo_path,
        "--refs",
        f"refs/heads/{branch}",
    ]


def add_local_exclude(git_dir: Path, repo_path: str) -> None:
    exclude_path = git_dir / "info" / "exclude"
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    rule = f"/{repo_path}"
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
        handle.write(f"# Local file preserved after branch history cleanup\n{rule}\n")


def rewrite(branch: str, repo_path: str, root: Path) -> tuple[str, str]:
    require_clean_worktree()
    require_filter_repo()
    file_path = require_file_and_history(root, branch, repo_path)
    old_head = git_text("rev-parse", branch)
    file_mode = stat.S_IMODE(file_path.stat().st_mode)

    with tempfile.TemporaryDirectory(prefix="git-tools-history-cleanup-") as temp:
        backup = Path(temp) / "preserved-file"
        shutil.copyfile(file_path, backup)
        try:
            result = subprocess.run(
                filter_command(branch, repo_path),
                cwd=root,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            if result.returncode:
                detail = result.stderr.decode("utf-8", errors="replace").strip()
                raise ToolError(f"git-filter-repo failed: {detail or 'unknown error'}")
        finally:
            file_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(backup, file_path)
            os.chmod(file_path, file_mode)

    git_dir = Path(git_text("rev-parse", "--absolute-git-dir"))
    add_local_exclude(git_dir, repo_path)
    new_head = git_text("rev-parse", branch)
    if git("log", "-1", "--format=%H", branch, "--", repo_path).stdout.strip():
        raise ToolError(
            "Verification failed: the path is still present in branch history."
        )
    return old_head, new_head


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Remove one file from every commit reachable from the current branch, "
            "then restore it as a locally excluded untracked file."
        )
    )
    parser.add_argument("path", nargs="?", help="Repository-relative file path")
    parser.add_argument("--branch", help="Current local branch (safety assertion)")
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip the CLEAN HISTORY confirmation prompt",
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
        raw_path = args.path or input("Repository-relative file path: ")
        repo_path = normalize_repo_path(raw_path)
        require_clean_worktree()
        file_path = require_file_and_history(root, branch, repo_path)

        print(f"Branch : {branch}")
        print(f"File   : {repo_path} (found, {file_path.stat().st_size} bytes)")
        print("Action : rewrite this branch and preserve the file locally")
        print("Push is not performed. Other refs are not rewritten.")
        if not args.yes and input("Type CLEAN HISTORY to continue: ").strip() != "CLEAN HISTORY":
            raise ToolError("Cancelled. No changes were made.")

        old_head, new_head = rewrite(branch, repo_path, root)
        print("\nDone.")
        print(f"Old HEAD: {old_head}")
        print(f"New HEAD: {new_head}")
        print(f"Preserved local file: {repo_path}")
        print("The path was added only to .git/info/exclude.")
        print("Existing Git hooks and core.hooksPath were not changed.")
        print("Review the rewritten log before any force push or squash transfer.")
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
