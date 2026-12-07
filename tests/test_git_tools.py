import subprocess
import unittest
from unittest import mock

from tools.maintenance import git_tools


class GitToolsTests(unittest.TestCase):
    def test_run_operation_forwards_arguments_to_standalone_script(self):
        completed = subprocess.CompletedProcess(args=[], returncode=7)
        with mock.patch.object(
            git_tools.subprocess,
            "run",
            return_value=completed,
        ) as execute:
            result = git_tools.run_operation(
                "remove-line",
                [".gitignore", "--text", "private/project"],
            )

        self.assertEqual(result, 7)
        self.assertEqual(execute.call_args.args[0][0], git_tools.sys.executable)
        self.assertEqual(
            execute.call_args.args[0][-3:],
            [".gitignore", "--text", "private/project"],
        )

    def test_unknown_operation_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unknown operation"):
            git_tools.run_operation("unknown", [])

    def test_usage_lists_every_operation(self):
        rendered = git_tools.usage()

        for operation in git_tools.OPERATIONS:
            self.assertIn(operation, rendered)


if __name__ == "__main__":
    unittest.main()
