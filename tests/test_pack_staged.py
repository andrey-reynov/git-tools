"""Exercise the CLI and the copied shell script in disposable local repositories."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.maintenance import git_tools


CLI = Path(git_tools.__file__).resolve()


class PackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src, self.dst = self.root / "source", self.root / "destination"
        self.package = self.src / ".git-tools/update.sh"
        self.env = {
            "PATH": os.environ["PATH"], "HOME": str(self.root), "LC_ALL": "C.UTF-8",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ALLOW_PROTOCOL": "",
            "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for directory, branch in ((self.src, "main"), (self.dst, "master")):
            directory.mkdir()
            self.git(directory, "init", "-q", "-b", branch)
            (directory / "file").write_text("baseline\n")
            (directory / "removed").write_text("old\n")
            (directory / "move").write_text("old name\n")
            (directory / "other").write_text("other\n")
            self.git(directory, "add", ".")
            self.git(directory, "commit", "-qm", branch)

    def call(self, cwd, *args, ok=True, answers=None):
        p = subprocess.run(args, cwd=cwd, env=self.env, capture_output=True, input=answers)
        self.assertEqual(p.returncode == 0, ok, (args, p.stdout, p.stderr))
        return p.stdout + p.stderr

    def git(self, cwd, *args):
        return self.call(cwd, "git", *args)

    def pack(self, *args, ok=True, cwd=None):
        return self.call(cwd or self.src, sys.executable, CLI, "pack", *args, ok=ok)

    def update(self, *args, ok=True, cwd=None):
        return self.call(cwd or self.dst, "bash", self.package, *args, ok=ok)

    def stage(self):
        (self.src / "file").write_text("from index\n")
        (self.src / "created").write_text("new\n")
        self.git(self.src, "add", ".")

    def test_repeat_pack_keeps_only_last_successful_package_and_local_ignore(self):
        self.stage()
        self.pack()
        first = self.package.read_bytes()
        (self.src / "file").write_text("v2\n")
        self.git(self.src, "add", ".")
        self.pack()
        second = self.package.read_bytes()
        self.assertNotEqual(first, second)
        self.assertNotIn(b".git-tools", self.git(self.src, "status", "--porcelain"))
        self.assertFalse((self.src / ".gitignore").exists())
        exclude = (self.src / ".git/info/exclude").read_text()
        self.assertEqual(exclude.splitlines().count("/.git-tools/"), 1)
        self.git(self.src, "add", "-f", ".git-tools/update.sh")
        self.pack(ok=False)
        self.assertEqual(self.package.read_bytes(), second)
        self.update("--apply")
        self.assertEqual((self.dst / "file").read_text(), "v2\n")

    def test_names_and_target_from_outside_and_custom_output_from_subdirectory(self):
        self.stage()
        self.pack("--name", "../outside", ok=False)
        self.pack("--name", "fix", "--output", "wrong", ok=False)
        self.pack("--name", "fix")
        self.package = self.package.with_name("fix.sh")
        self.update("--check", "--target", "destination", cwd=self.root)
        self.update("--target", self.dst, "--apply", cwd=self.root)
        self.assertEqual((self.dst / "file").read_text(), "from index\n")
        self.update("--reverse", "--target", self.dst, cwd=self.root)
        self.assertEqual(self.git(self.dst, "status", "--porcelain"), b"")
        self.package = self.src / "sub/another dir/new.sh"
        (self.src / "sub").mkdir()
        self.pack("-o", "another dir/new.sh", cwd=self.src / "sub")
        self.update("--check")

    def test_symlink_output_and_tracked_files_are_protected(self):
        self.stage()
        self.pack("--output", self.src / "file", ok=False)
        (self.src / ".git-tools").symlink_to(self.root, target_is_directory=True)
        self.pack(ok=False)
        self.assertFalse((self.root / "update.sh").exists())
        self.package.parent.unlink()
        self.package.parent.mkdir()
        self.package.symlink_to(self.src / "file")
        self.pack(ok=False)
        self.assertEqual((self.src / "file").read_text(), "from index\n")

    def test_pack_menu_changes_destination_and_cancels(self):
        self.stage()
        self.call(self.src, sys.executable, CLI, "pack", "-i", answers=b"0\n")
        self.assertFalse(self.package.exists())
        output = self.call(self.src, sys.executable, CLI, "pack", "-i",
                           answers=b"2\nmy.sh\n3\n../out\n1\n")
        self.assertIn(b"M   file", output)
        self.package = self.root / "out/my.sh"
        self.update("--check")

    @unittest.skipUnless(os.name == "posix", "requires a terminal")
    def test_embedded_menu_checks_changed_target_and_reverses(self):
        import pty

        self.stage()
        self.pack()

        def run(answers):
            master, slave = pty.openpty()
            try:
                with subprocess.Popen(["bash", self.package], cwd=self.src, env=self.env,
                                      stdin=slave, stdout=slave, stderr=slave) as process:
                    os.write(master, answers)
                    try:
                        self.assertEqual(process.wait(timeout=5), 0)
                    finally:
                        if process.poll() is None:
                            process.kill()
            finally:
                os.close(master)
                os.close(slave)

        run(b"1\n2\n../destination\n3\n\n1\n")
        self.assertEqual((self.dst / "file").read_text(), "from index\n")
        run(b"2\n../destination\n4\n1\n")
        self.assertEqual(self.git(self.dst, "status", "--porcelain"), b"")

    def test_global_launcher_menu_from_another_repo(self):
        launcher = self.root / "git-tools"
        launcher.symlink_to(CLI)
        self.stage()
        output = self.call(self.src, launcher, answers=b"1\n2\nmenu\n1\n")
        self.assertIn(b"menu.sh", output)
        self.package = self.package.with_name("menu.sh")
        self.update("--check")
        self.call(self.src, launcher, answers=b"1\n0\n0\n")
        self.assertFalse((self.src / ".git-tools/update.sh").exists())

    def test_round_trip_binary_mode_rename_and_partial_stage(self):
        self.stage()
        self.git(self.src, "mv", "move", "new name")
        self.git(self.src, "rm", "-q", "removed")
        name = "данные $(touch unexpected) \t\n'\".bin"
        content = bytes(range(256)) * 4
        (self.src / name).write_bytes(content)
        (self.src / "other").chmod(0o755)
        self.git(self.src, "add", ".")
        (self.src / "file").write_text("unstaged\n")
        (self.src / "created").unlink()
        (self.src / "untracked").write_text("untracked\n")
        old_index = self.git(self.src, "diff", "--cached", "--binary")
        (self.src / "sub").mkdir()
        self.pack(cwd=self.src / "sub")
        self.assertEqual(self.git(self.src, "diff", "--cached", "--binary"), old_index)
        self.assertFalse(self.package.stat().st_mode & 0o077)
        self.update()
        self.update("--check")
        self.assertEqual(self.git(self.dst, "status", "--porcelain"), b"")
        self.update("--apply")
        self.assertEqual((self.dst / "file").read_text(), "from index\n")
        self.assertEqual((self.dst / "created").read_text(), "new\n")
        self.assertEqual((self.dst / name).read_bytes(), content)
        self.assertTrue((self.dst / "other").stat().st_mode & 0o100)
        self.assertEqual((self.dst / "new name").read_text(), "old name\n")
        for missing in ("removed", "move", "untracked", "unexpected"):
            self.assertFalse((self.dst / missing).exists())
        self.assertEqual(self.git(self.dst, "diff", "--cached"), b"")
        self.update("--apply", ok=False)
        self.update("--reverse", "--check")
        self.assertTrue((self.dst / name).exists())
        self.update("--reverse")
        self.assertEqual(self.git(self.dst, "status", "--porcelain"), b"")
        self.update("--reverse", ok=False)

    def test_local_changes_elsewhere_are_preserved(self):
        self.stage()
        self.pack()
        (self.dst / "other").write_text("staged")
        self.git(self.dst, "add", "other")
        (self.dst / "other").write_text("local")
        self.update("--apply")
        self.update("--reverse")
        self.assertEqual(self.git(self.dst, "show", ":other"), b"staged")
        self.assertEqual((self.dst / "other").read_text(), "local")

    def test_conflicts_stop_the_entire_patch(self):
        self.stage()
        self.pack()
        (self.dst / "file").write_text("local")
        self.update("--apply", ok=False)
        self.assertEqual((self.dst / "file").read_text(), "local")
        self.assertFalse((self.dst / "created").exists())
        self.git(self.dst, "add", "file")
        (self.dst / "file").write_text("baseline\n")
        self.update("--apply", ok=False)
        self.assertEqual(self.git(self.dst, "show", ":file"), b"local")
        self.git(self.dst, "commit", "-qm", "different base")
        self.update("--check", ok=False)
        self.assertFalse((self.dst / "created").exists())

    def test_ignored_collision_and_edits_after_apply(self):
        self.stage()
        self.pack()
        (self.dst / ".gitignore").write_text("created\n")
        (self.dst / "created").write_text("private\n")
        self.update("--apply", ok=False)
        self.assertEqual((self.dst / "file").read_text(), "baseline\n")
        (self.dst / "created").unlink()
        self.update("--apply")
        (self.dst / "created").write_text("later\n")
        self.update("--reverse", ok=False)
        self.assertEqual((self.dst / "created").read_text(), "later\n")
        self.assertEqual((self.dst / "file").read_text(), "from index\n")

    def test_wrong_directory_and_symlink_parent(self):
        (self.src / "sub").mkdir()
        (self.src / "sub/file").write_text("new")
        self.git(self.src, "add", ".")
        self.pack()
        (self.dst / "inner").mkdir()
        self.update("--apply", cwd=self.dst / "inner", ok=False)
        self.update("--check", cwd=self.root, ok=False)
        (self.dst / "sub").symlink_to(self.root, target_is_directory=True)
        self.update("--apply", ok=False)
        self.assertFalse((self.root / "file").exists())

    def test_corruption_and_truncation(self):
        self.stage()
        self.pack()
        data = self.package.read_bytes()
        start = data.index(b"b'''\n") + 5
        for invalid in (data[:start] + b"AAAA" + data[start + 4:], data[:start + 8]):
            self.package.write_bytes(invalid)
            self.update("--apply", ok=False)
            self.assertEqual(self.git(self.dst, "status", "--porcelain"), b"")

    def test_secrets_and_databases_including_deleted_content(self):
        for name in (".env", "nested/.env.prod", "archive.sqlite3-wal", "private.key", "credentials.json"):
            with self.subTest(path=name):
                path = self.src / name
                path.parent.mkdir(exist_ok=True)
                path.write_text("test")
                self.git(self.src, "add", ".")
                self.pack(ok=False)
                self.git(self.src, "rm", "-qf", name)
        file = self.src / "file"
        file.write_bytes(b"SQLite format 3\0test")
        self.git(self.src, "add", ".")
        self.pack(ok=False)
        file.write_text("PASSWORD=fake-value-for-test\n")
        self.git(self.src, "add", ".")
        self.git(self.src, "commit", "-qm", "fake")
        file.write_text("sanitized\n")
        self.git(self.src, "add", ".")
        self.assertNotIn(b"fake-value-for-test", self.pack(ok=False))
        self.assertFalse(self.package.exists())

    def test_copy_with_crlf_and_automatic_git_conversions(self):
        self.stage()
        self.pack()
        self.package.write_bytes(self.package.read_bytes().replace(b"\n", b"\r\n"))
        self.git(self.dst, "config", "core.autocrlf", "true")
        self.update("--apply")
        self.assertEqual((self.dst / "file").read_bytes(), b"from index\n")
        self.update("--reverse")
        self.assertEqual((self.dst / "file").read_bytes(), b"baseline\n")
        self.assertEqual(self.git(self.dst, "config", "core.autocrlf"), b"true\n")
        for rule in ("filter=custom", "text eol=crlf"):
            (self.dst / ".gitattributes").write_text(f"created {rule}\n")
            self.update("--apply", ok=False)
            self.assertFalse((self.dst / "created").exists())
            self.assertEqual((self.dst / "file").read_bytes(), b"baseline\n")

    def test_reject_submodule_and_unmerged_index(self):
        head = self.git(self.src, "rev-parse", "HEAD").decode().strip()
        self.git(self.src, "update-index", "--add", "--cacheinfo", "160000", head, "sub")
        self.pack(ok=False)
        self.git(self.src, "update-index", "--force-remove", "sub")
        self.git(self.src, "switch", "-qc", "conflict")
        (self.src / "file").write_text("side\n")
        self.git(self.src, "commit", "-qam", "side")
        self.git(self.src, "switch", "-q", "main")
        (self.src / "file").write_text("main\n")
        self.git(self.src, "commit", "-qam", "main")
        self.call(self.src, "git", "merge", "conflict", ok=False)
        self.pack(ok=False)
        self.assertFalse(self.package.exists())

    def test_empty_files_first_commit_and_changed_index(self):
        fresh = self.root / "new"
        fresh.mkdir()
        self.git(fresh, "init", "-q")
        (fresh / "empty").touch()
        self.git(fresh, "add", ".")
        self.pack("--output", self.package, cwd=fresh)
        self.update("--apply")
        self.assertEqual((self.dst / "empty").read_bytes(), b"")
        self.git(self.dst, "add", "empty")
        self.update("--reverse", ok=False)
        self.assertEqual(self.git(self.dst, "show", ":empty"), b"")

    def test_no_stage_existing_output_and_symlink_rejected(self):
        (self.src / "file").write_text("unstaged\n")
        self.pack(ok=False)
        (self.src / "link").symlink_to("file")
        self.git(self.src, "add", ".")
        self.pack(ok=False)
        self.git(self.src, "rm", "-qf", "link")
        self.package.parent.mkdir()
        self.package.write_text("keep")
        self.pack(ok=False)
        self.assertEqual(self.package.read_text(), "keep")
        self.package = self.root / "another name.sh"
        self.pack("--output", self.package)
        self.update("--check")


if __name__ == "__main__":
    unittest.main()
