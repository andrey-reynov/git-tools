#!/usr/bin/env python3
"""Squash a local work branch, push it, and merge it into a target branch."""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tools.maintenance import squash_branch


class ToolError(RuntimeError):
    """Expected operator-facing error."""


@dataclass(frozen=True)
class PublishResult:
    source: str
    feature: str
    target: str
    remote: str


def inferred_feature(source: str) -> str:
    if not source.endswith("-local"):
        raise ToolError("Source branch must end with -local.")
    feature = source[: -len("-local")]
    if not feature.startswith("feature/"):
        raise ToolError("Source branch must use feature/<name>-local format.")
    return feature


def require_branch(branch: str, branches: list[str]) -> None:
    if branch not in branches:
        raise ToolError(f"Local branch does not exist: {branch}")


def require_remote(remote: str) -> None:
    remotes = squash_branch.git_text("remote").splitlines()
    if remote not in remotes:
        raise ToolError(f"Git remote does not exist: {remote}")


def abort_merge() -> None:
    squash_branch.git("merge", "--abort", check=False)


def synchronize_target(source: str, target: str, remote: str) -> None:
    """Merge the latest remote target before publishing any feature changes."""
    fetched = squash_branch.git("fetch", remote, target, check=False)
    if fetched.returncode:
        detail = fetched.stderr.decode("utf-8", errors="replace").strip()
        raise ToolError(f"Could not fetch {remote}/{target}: {detail}")
    squash_branch.git("switch", target)
    synchronized = squash_branch.git(
        "merge",
        "--no-edit",
        f"{remote}/{target}",
        check=False,
    )
    if synchronized.returncode:
        detail = synchronized.stderr.decode("utf-8", errors="replace").strip()
        abort_merge()
        squash_branch.git("switch", source, check=False)
        raise ToolError(
            "Local and remote target histories could not be synchronized; "
            f"the merge was aborted: {detail}"
        )
    squash_branch.git("switch", source)


def publish_local_branch(
    source: str,
    feature: str,
    target: str,
    message: str,
    *,
    remote: str = "origin",
) -> PublishResult:
    squash_branch.require_repository()
    squash_branch.require_clean_worktree()
    branches = squash_branch.local_branches()
    require_branch(source, branches)
    require_branch(feature, branches)
    require_branch(target, branches)
    require_remote(remote)
    if source == feature or feature == target or source == target:
        raise ToolError("Source, feature, and target branches must be different.")
    if inferred_feature(source) != feature:
        raise ToolError(
            f"Expected feature branch {inferred_feature(source)}, got {feature}."
        )
    clean_message = message.strip()
    if not clean_message:
        raise ToolError("Commit message is required for publication.")

    synchronize_target(source, target, remote)
    squash_branch.apply_transfer(source, feature, clean_message)
    pushed_feature = squash_branch.git(
        "push",
        "--set-upstream",
        remote,
        feature,
        check=False,
    )
    if pushed_feature.returncode:
        detail = pushed_feature.stderr.decode("utf-8", errors="replace").strip()
        raise ToolError(f"Feature push was rejected: {detail}")

    squash_branch.git("switch", target)
    merged = squash_branch.git(
        "merge",
        "--no-ff",
        feature,
        "-m",
        f"Merge {feature} into {target}",
        check=False,
    )
    if merged.returncode:
        detail = merged.stderr.decode("utf-8", errors="replace").strip()
        abort_merge()
        squash_branch.git("switch", feature, check=False)
        raise ToolError(
            "Feature was pushed, but the target merge conflicted and was aborted: "
            f"{detail}"
        )

    pushed_target = squash_branch.git("push", remote, target, check=False)
    if pushed_target.returncode:
        detail = pushed_target.stderr.decode("utf-8", errors="replace").strip()
        raise ToolError(
            "Target was merged locally, but its push was rejected. "
            f"Resolve remote divergence before retrying: {detail}"
        )
    return PublishResult(source, feature, target, remote)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Transfer feature/<name>-local to feature/<name> as one commit, "
            "push the feature, merge it into a target, and push the target."
        )
    )
    parser.add_argument("--source", help="Local working branch; defaults to current")
    parser.add_argument("--feature", help="Clean feature branch; inferred from source")
    parser.add_argument("--target", default="development", help="Merge target branch")
    parser.add_argument("--remote", default="origin", help="Git remote")
    parser.add_argument("--message", help="Squashed feature commit message")
    return parser.parse_args()


def main() -> int:
    try:
        args = parse_args()
        source = args.source or squash_branch.current_branch()
        if not source:
            raise ToolError("Could not determine the current source branch.")
        feature = args.feature or inferred_feature(source)
        message = args.message or input("Squash commit message: ").strip()
        print(f"Source : {source}")
        print(f"Feature: {feature}")
        print(f"Target : {args.target}")
        print(f"Remote : {args.remote}")
        if input("Type PUBLISH to continue: ").strip() != "PUBLISH":
            raise ToolError("Cancelled. No changes were made.")
        result = publish_local_branch(
            source,
            feature,
            args.target,
            message,
            remote=args.remote,
        )
        print(f"Published {result.feature} and merged it into {result.target}.")
        print(f"Current branch: {result.target}")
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
