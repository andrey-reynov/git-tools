import tempfile
import unittest
from pathlib import Path

from tools.maintenance import remove_line_from_file_history as cleanup


class RemoveLineFromFileHistoryToolTests(unittest.TestCase):
    def test_remove_exact_line_preserves_other_lines_and_lf(self):
        contents = b"alpha\nprivate/project\nomega\n"

        self.assertEqual(
            cleanup.remove_exact_line(contents, b"private/project"),
            b"alpha\nomega\n",
        )

    def test_remove_exact_line_preserves_crlf(self):
        contents = b"alpha\r\nprivate/project\r\nomega\r\n"

        self.assertEqual(
            cleanup.remove_exact_line(contents, b"private/project"),
            b"alpha\r\nomega\r\n",
        )

    def test_remove_exact_line_does_not_remove_substring(self):
        contents = b"prefix-private/project-suffix\n"

        self.assertEqual(
            cleanup.remove_exact_line(contents, b"private/project"),
            contents,
        )

    def test_normalize_line_rejects_empty_value(self):
        with self.assertRaisesRegex(cleanup.ToolError, "must not be empty"):
            cleanup.normalize_line("\n")

    def test_filter_command_limits_rewrite_to_current_branch(self):
        command = cleanup.filter_command("feature/git-tools")

        self.assertEqual(command[-2:], ["--refs", "refs/heads/feature/git-tools"])
        self.assertIn("--file-info-callback", command)

    def test_add_local_ignore_rule_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            git_dir = Path(temp)
            cleanup.add_local_ignore_rule(git_dir, "config/private-projects.yaml")
            cleanup.add_local_ignore_rule(git_dir, "config/private-projects.yaml")
            lines = (git_dir / "info" / "exclude").read_text(
                encoding="utf-8"
            ).splitlines()

        self.assertEqual(lines.count("config/private-projects.yaml"), 1)


if __name__ == "__main__":
    unittest.main()
