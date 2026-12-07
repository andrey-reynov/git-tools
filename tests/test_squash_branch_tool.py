import subprocess
import unittest
from unittest.mock import patch

from tools.maintenance import squash_branch


class SquashBranchToolTests(unittest.TestCase):
    def test_suggest_target_removes_local_suffix_when_branch_exists(self):
        self.assertEqual(
            squash_branch.suggest_target(
                "feature/jira-workers-local",
                ["feature/jira-workers-local", "feature/jira-workers"],
            ),
            "feature/jira-workers",
        )

    def test_suggest_target_returns_none_when_target_does_not_exist(self):
        self.assertIsNone(
            squash_branch.suggest_target(
                "feature/jira-workers-local",
                ["feature/jira-workers-local"],
            )
        )

    def test_validate_selection_rejects_same_branch(self):
        with self.assertRaisesRegex(squash_branch.ToolError, "must be different"):
            squash_branch.validate_selection("feature/a", "feature/a", ["feature/a"])

    def test_dirty_worktree_is_rejected(self):
        with patch.object(squash_branch, "git_text", return_value=" M tracked.txt"):
            with self.assertRaisesRegex(squash_branch.ToolError, "not clean"):
                squash_branch.require_clean_worktree()

    def test_endpoint_patch_compares_branch_trees_directly(self):
        completed = subprocess.CompletedProcess(
            args=[], returncode=0, stdout=b"patch", stderr=b""
        )
        with patch.object(squash_branch, "git", return_value=completed) as git_mock:
            result = squash_branch.endpoint_patch("target", "source")

        self.assertEqual(result, b"patch")
        git_mock.assert_called_once_with(
            "diff", "--binary", "--full-index", "target", "source"
        )

    def test_blank_message_leaves_applied_changes_staged(self):
        patch_result = subprocess.CompletedProcess(
            args=[], returncode=0, stdout=b"patch", stderr=b""
        )
        apply_result = subprocess.CompletedProcess(
            args=[], returncode=0, stdout=b"", stderr=b""
        )
        with (
            patch.object(squash_branch, "require_clean_worktree"),
            patch.object(
                squash_branch,
                "endpoint_patch",
                return_value=patch_result.stdout,
            ),
            patch.object(
                squash_branch,
                "git",
                side_effect=[
                    apply_result,
                    apply_result,
                ],
            ) as git_mock,
        ):
            result = squash_branch.apply_transfer("source", "target", "   ")

        self.assertFalse(result.committed)
        self.assertEqual(git_mock.call_count, 2)

    def test_message_creates_commit(self):
        command_result = subprocess.CompletedProcess(
            args=[], returncode=0, stdout=b"", stderr=b""
        )
        with (
            patch.object(squash_branch, "require_clean_worktree"),
            patch.object(squash_branch, "endpoint_patch", return_value=b"patch"),
            patch.object(
                squash_branch,
                "git",
                side_effect=[command_result, command_result, command_result],
            ) as git_mock,
        ):
            result = squash_branch.apply_transfer(
                "source",
                "target",
                "  Squashed update  ",
            )

        self.assertTrue(result.committed)
        self.assertEqual(
            git_mock.call_args_list[-1].args,
            ("commit", "-m", "Squashed update"),
        )


if __name__ == "__main__":
    unittest.main()
