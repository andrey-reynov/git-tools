import tempfile
import unittest
from pathlib import Path

from tools.maintenance import remove_file_from_branch_history as cleanup


class RemoveFileFromBranchHistoryToolTests(unittest.TestCase):
    def test_normalize_repo_path_accepts_relative_file(self):
        self.assertEqual(
            cleanup.normalize_repo_path("config/local-projects.yaml"),
            "config/local-projects.yaml",
        )

    def test_normalize_repo_path_rejects_parent_traversal(self):
        with self.assertRaisesRegex(cleanup.ToolError, "repository-relative"):
            cleanup.normalize_repo_path("../outside.yaml")

    def test_normalize_repo_path_rejects_git_metadata(self):
        with self.assertRaisesRegex(cleanup.ToolError, "repository-relative"):
            cleanup.normalize_repo_path(".git/config")

    def test_filter_command_limits_rewrite_to_selected_branch(self):
        self.assertEqual(
            cleanup.filter_command("feature/example-local", "config/private.yaml"),
            [
                "git-filter-repo",
                "--force",
                "--partial",
                "--invert-paths",
                "--path",
                "config/private.yaml",
                "--refs",
                "refs/heads/feature/example-local",
            ],
        )

    def test_add_local_exclude_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            git_dir = Path(temp)
            cleanup.add_local_exclude(git_dir, "config/private.yaml")
            cleanup.add_local_exclude(git_dir, "config/private.yaml")
            lines = (git_dir / "info" / "exclude").read_text(
                encoding="utf-8"
            ).splitlines()

        self.assertEqual(lines.count("/config/private.yaml"), 1)

if __name__ == "__main__":
    unittest.main()
