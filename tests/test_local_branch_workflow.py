"""Static specifications for the Git Tools local branch workflow."""

from __future__ import annotations

import subprocess
import unittest
from unittest import mock

from tools.maintenance import publish_local_branch, start_local_branch


def completed(returncode: int = 0, stderr: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], returncode, stdout=b"", stderr=stderr)


class StartLocalBranchTests(unittest.TestCase):
    def test_name_accepts_short_feature_and_local_forms(self) -> None:
        with mock.patch.object(
            start_local_branch.squash_branch,
            "git",
            return_value=completed(),
        ):
            self.assertEqual(
                start_local_branch.normalized_name("reporting"),
                "reporting",
            )
            self.assertEqual(
                start_local_branch.normalized_name("feature/reporting-local"),
                "reporting",
            )

    def test_pair_is_created_from_same_base_and_switches_to_local(self) -> None:
        with (
            mock.patch.object(start_local_branch.squash_branch, "require_repository"),
            mock.patch.object(start_local_branch.squash_branch, "require_clean_worktree"),
            mock.patch.object(
                start_local_branch,
                "branch_exists",
                side_effect=[False, False, True],
            ),
            mock.patch.object(
                start_local_branch,
                "normalized_name",
                return_value="reporting",
            ),
            mock.patch.object(
                start_local_branch.squash_branch,
                "git",
                side_effect=[completed(), completed()],
            ) as git_mock,
        ):
            result = start_local_branch.create_branch_pair("reporting", "development")

        self.assertEqual(result, ("feature/reporting", "feature/reporting-local"))
        self.assertEqual(
            git_mock.call_args_list[0].args,
            ("branch", "feature/reporting", "development"),
        )
        self.assertEqual(
            git_mock.call_args_list[1].args,
            ("switch", "--create", "feature/reporting-local", "feature/reporting"),
        )

    def test_menu_selects_feature_name_and_base_branch(self) -> None:
        with (
            mock.patch.object(
                start_local_branch,
                "select_one",
                side_effect=["name", "base", "start"],
            ),
            mock.patch.object(
                start_local_branch.squash_branch,
                "current_branch",
                return_value="feature/git-tools",
            ),
            mock.patch.object(
                start_local_branch.squash_branch,
                "select_branch",
                return_value="main",
            ) as select_branch,
            mock.patch.object(
                start_local_branch,
                "normalized_name",
                return_value="reporting",
            ),
            mock.patch.object(
                start_local_branch,
                "create_branch_pair",
                return_value=("feature/reporting", "feature/reporting-local"),
            ) as create,
        ):
            result = start_local_branch.run_menu(
                ["development", "main", "feature/git-tools"],
                read_name=lambda _prompt: "reporting",
            )

        select_branch.assert_called_once_with(
            "SELECT BASE BRANCH",
            ["development", "main", "feature/git-tools"],
            selected="development",
        )
        create.assert_called_once_with("reporting", "main")
        self.assertEqual(result, ("feature/reporting", "feature/reporting-local"))


class PublishLocalBranchTests(unittest.TestCase):
    def test_feature_is_inferred_only_from_local_branch(self) -> None:
        self.assertEqual(
            publish_local_branch.inferred_feature("feature/reporting-local"),
            "feature/reporting",
        )
        with self.assertRaisesRegex(publish_local_branch.ToolError, "end with -local"):
            publish_local_branch.inferred_feature("feature/reporting")

    def test_publish_squashes_pushes_merges_and_pushes_target(self) -> None:
        with (
            mock.patch.object(publish_local_branch.squash_branch, "require_repository"),
            mock.patch.object(
                publish_local_branch.squash_branch,
                "require_clean_worktree",
            ),
            mock.patch.object(
                publish_local_branch.squash_branch,
                "local_branches",
                return_value=[
                    "feature/reporting-local",
                    "feature/reporting",
                    "development",
                ],
            ),
            mock.patch.object(publish_local_branch, "require_remote"),
            mock.patch.object(
                publish_local_branch,
                "synchronize_target",
            ) as synchronize,
            mock.patch.object(
                publish_local_branch.squash_branch,
                "apply_transfer",
            ) as transfer,
            mock.patch.object(
                publish_local_branch.squash_branch,
                "git",
                side_effect=[completed(), completed(), completed(), completed()],
            ) as git_mock,
        ):
            result = publish_local_branch.publish_local_branch(
                "feature/reporting-local",
                "feature/reporting",
                "development",
                "Reporting update",
            )

        transfer.assert_called_once_with(
            "feature/reporting-local",
            "feature/reporting",
            "Reporting update",
        )
        synchronize.assert_called_once_with(
            "feature/reporting-local",
            "development",
            "origin",
        )
        self.assertEqual(
            git_mock.call_args_list[0].args[:4],
            ("push", "--set-upstream", "origin", "feature/reporting"),
        )
        self.assertEqual(git_mock.call_args_list[1].args, ("switch", "development"))
        self.assertEqual(
            git_mock.call_args_list[2].args[:3],
            ("merge", "--no-ff", "feature/reporting"),
        )
        self.assertEqual(
            git_mock.call_args_list[3].args,
            ("push", "origin", "development"),
        )
        self.assertEqual(result.target, "development")

    def test_conflicted_merge_is_aborted_after_feature_push(self) -> None:
        with (
            mock.patch.object(publish_local_branch.squash_branch, "require_repository"),
            mock.patch.object(
                publish_local_branch.squash_branch,
                "require_clean_worktree",
            ),
            mock.patch.object(
                publish_local_branch.squash_branch,
                "local_branches",
                return_value=["feature/a-local", "feature/a", "development"],
            ),
            mock.patch.object(publish_local_branch, "require_remote"),
            mock.patch.object(publish_local_branch, "synchronize_target"),
            mock.patch.object(publish_local_branch.squash_branch, "apply_transfer"),
            mock.patch.object(publish_local_branch, "abort_merge") as abort,
            mock.patch.object(
                publish_local_branch.squash_branch,
                "git",
                side_effect=[completed(), completed(), completed(1, b"conflict"), completed()],
            ),
        ):
            with self.assertRaisesRegex(publish_local_branch.ToolError, "conflicted"):
                publish_local_branch.publish_local_branch(
                    "feature/a-local",
                    "feature/a",
                    "development",
                    "Update",
                )

        abort.assert_called_once_with()

    def test_diverged_target_is_merged_with_remote_before_publication(self) -> None:
        with (
            mock.patch.object(
                publish_local_branch.squash_branch,
                "git",
                side_effect=[completed(), completed(), completed(), completed()],
            ) as git_mock,
        ):
            publish_local_branch.synchronize_target(
                "feature/a-local",
                "development",
                "origin",
            )

        self.assertEqual(
            git_mock.call_args_list[0].args,
            ("fetch", "origin", "development"),
        )
        self.assertEqual(git_mock.call_args_list[1].args, ("switch", "development"))
        self.assertEqual(
            git_mock.call_args_list[2].args,
            ("merge", "--no-edit", "origin/development"),
        )
        self.assertEqual(git_mock.call_args_list[3].args, ("switch", "feature/a-local"))


if __name__ == "__main__":
    unittest.main()
