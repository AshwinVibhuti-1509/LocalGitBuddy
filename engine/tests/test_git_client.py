"""Offline Git-client tests; real Git fixtures are isolated temporary repositories."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from localgitbuddy import git_client as gc

SECRET = "synthetic-secret-do-not-display"
PREFIX = ["git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false"]
DIFF = ["diff", "--cached", "--patch", "--no-ext-diff", "--no-textconv",
        "--no-color", "--no-relative", "--submodule=short", "--ignore-submodules=dirty",
        "--no-renames", "--word-diff=none", "--line-prefix=",
        "--output-indicator-new=+", "--output-indicator-old=-",
        "--output-indicator-context= ", "--"]
UNMERGED = ["ls-files", "--unmerged", "--full-name", "-z", "--", ":/"]


def completed(stdout=b"", returncode=0, stderr=b""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


class GitClientUnitTests(unittest.TestCase):
    def setUp(self):
        p = patch.object(gc.subprocess, "run")
        self.run = p.start()
        self.addCleanup(p.stop)
        self.run.side_effect = [completed(b"true\n"), completed(), completed(b"diff\n")]

    def test_command_arguments_and_options(self):
        self.assertEqual(gc.get_staged_diff(cwd="synthetic path"), "diff\n")
        calls = self.run.call_args_list
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0].args[0], PREFIX + ["rev-parse", "--is-inside-work-tree"])
        self.assertEqual(calls[1].args[0], PREFIX + UNMERGED)
        self.assertEqual(calls[2].args[0], PREFIX + DIFF)
        for call in calls:
            kw = call.kwargs
            self.assertIs(kw["shell"], False)
            self.assertEqual(kw["cwd"], "synthetic path")
            self.assertEqual(kw["timeout"], 30.0)
            self.assertEqual(kw["stdin"], subprocess.DEVNULL)
            self.assertEqual(kw["stdout"], subprocess.PIPE)
            self.assertEqual(kw["stderr"], subprocess.PIPE)
            self.assertEqual(kw["env"]["GIT_OPTIONAL_LOCKS"], "0")
            self.assertEqual(kw["env"]["GIT_NO_LAZY_FETCH"], "1")
            self.assertEqual(kw["env"]["GIT_ALLOW_PROTOCOL"], "")
            self.assertEqual(kw["env"]["GIT_TERMINAL_PROMPT"], "0")
            self.assertEqual(kw["env"]["LC_ALL"], "C")
            self.assertEqual(kw["env"]["LANGUAGE"], "C")
            self.assertNotIn("text", kw)

    def test_missing_git(self):
        self.run.side_effect = FileNotFoundError(SECRET)
        with self.assertRaises(gc.GitUnavailableError) as cm:
            gc.get_staged_diff()
        self.assertNotIn(SECRET, str(cm.exception))
        self.assertTrue(cm.exception.__suppress_context__)

    def test_timeout_on_either_command(self):
        for effects in ([subprocess.TimeoutExpired(SECRET, 30, output=SECRET, stderr=SECRET)],
                        [completed(b"true\n"), subprocess.TimeoutExpired(SECRET, 30, stderr=SECRET)],
                        [completed(b"true\n"), completed(), subprocess.TimeoutExpired(SECRET, 30, stderr=SECRET)]):
            with self.subTest(effects=len(effects)):
                self.run.side_effect = effects
                with self.assertRaises(gc.GitTimeoutError) as cm:
                    gc.get_staged_diff()
                self.assertNotIn(SECRET, str(cm.exception))
                self.assertTrue(cm.exception.__suppress_context__)

    def test_other_os_error(self):
        self.run.side_effect = PermissionError(SECRET)
        with self.assertRaises(gc.GitCommandError) as cm:
            gc.get_staged_diff()
        self.assertNotIn(SECRET, str(cm.exception))

    def test_outside_repository_and_bare(self):
        for result in (completed(returncode=128, stderr=SECRET.encode()), completed(b"false\n")):
            with self.subTest(result=result.returncode):
                self.run.reset_mock()
                self.run.side_effect = [result]
                with self.assertRaises(gc.GitRepositoryError) as cm:
                    gc.get_staged_diff()
                self.assertNotIn(SECRET, str(cm.exception))
                self.run.assert_called_once()

    def test_git_diff_failure_sanitized(self):
        self.run.side_effect = [completed(b"true\n"), completed(), completed(SECRET.encode(), 1, SECRET.encode())]
        with self.assertRaises(gc.GitCommandError) as cm:
            gc.get_staged_diff()
        self.assertNotIn(SECRET, str(cm.exception))

    def test_empty(self):
        self.run.side_effect = [completed(b"true\n"), completed(), completed()]
        self.assertEqual(gc.get_staged_diff(), "")

    def test_unicode_exact(self):
        text = "+ಕನ್ನಡ हिंदी café 日本語 👩‍💻\r\n"
        self.run.side_effect = [completed(b"true\n"), completed(), completed(text.encode("utf-8"))]
        self.assertEqual(gc.get_staged_diff(), text)

    def test_invalid_utf8_rejected(self):
        self.run.side_effect = [completed(b"true\n"), completed(), completed(SECRET.encode() + b"\xff")]
        with self.assertRaises(gc.GitDiffEncodingError) as cm:
            gc.get_staged_diff()
        self.assertNotIn(SECRET, str(cm.exception))
        self.assertTrue(cm.exception.__suppress_context__)

    def test_default_size_boundary(self):
        data = b"a" * (256 * 1024)
        self.assertEqual(gc.MAX_STAGED_DIFF_BYTES, len(data))
        self.run.side_effect = [completed(b"true\n"), completed(), completed(data)]
        self.assertEqual(gc.get_staged_diff(), data.decode())
        self.run.side_effect = [completed(b"true\n"), completed(), completed(data + b"a")]
        with self.assertRaises(gc.GitDiffSizeError):
            gc.get_staged_diff()

    def test_custom_size_uses_bytes(self):
        data = "é".encode()
        self.run.side_effect = [completed(b"true\n"), completed(), completed(data)]
        self.assertEqual(gc.get_staged_diff(max_bytes=2), "é")
        self.run.side_effect = [completed(b"true\n"), completed(), completed(data)]
        with self.assertRaises(gc.GitDiffSizeError):
            gc.get_staged_diff(max_bytes=1)

    def test_invalid_size_before_subprocess(self):
        for value in (-1, True, "5", 1.5):
            with self.subTest(value=value), self.assertRaises(gc.GitDiffSizeError):
                gc.get_staged_diff(max_bytes=value)
        self.run.assert_not_called()

    def test_unmerged_check_failure_sanitized(self):
        self.run.side_effect = [completed(b"true\n"), completed(SECRET.encode(), 1, SECRET.encode())]
        with self.assertRaises(gc.GitCommandError) as cm:
            gc.get_staged_diff()
        self.assertNotIn(SECRET, str(cm.exception))
        self.assertEqual(self.run.call_count, 2)

    def test_unmerged_check_short_circuits_diff(self):
        self.run.side_effect = [completed(b"true\n"), completed(SECRET.encode() + b"\0")]
        with self.assertRaises(gc.GitUnmergedIndexError) as cm:
            gc.get_staged_diff()
        self.assertNotIn(SECRET, str(cm.exception))
        self.assertIn("resolve conflicts manually", str(cm.exception))
        self.assertEqual(self.run.call_count, 2)

    def test_conflict_summary_after_preflight_rejected(self):
        self.run.side_effect = [completed(b"true\n"), completed(), completed(f"* Unmerged path {SECRET}\n".encode())]
        with self.assertRaises(gc.GitUnmergedIndexError) as cm:
            gc.get_staged_diff()
        self.assertNotIn(SECRET, str(cm.exception))

    def test_binary_summary_sanitized(self):
        summary = f"Binary files a/{SECRET} and b/{SECRET} differ\n".encode()
        self.run.side_effect = [completed(b"true\n"), completed(), completed(summary)]
        with self.assertRaises(gc.GitIncompletePatchError) as cm:
            gc.get_staged_diff()
        self.assertNotIn(SECRET, str(cm.exception))


@unittest.skipUnless(shutil.which("git"), "Git executable unavailable")
class GitClientIntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="lgb synthetic ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        # Do not inherit a developer's Git repository overrides or global config.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_SYSTEM=os.devnull, GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
        p = patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.repo = self.root / "repo with spaces"
        self.repo.mkdir()
        self.git("init", "--quiet", "--template=")
        self.git("config", "user.name", "Synthetic Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")

    def git(self, *args):
        # Repository-modifying commands here are fixture setup only.
        return subprocess.run(["git", *args], cwd=self.repo, shell=False, check=True,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=30).stdout

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)

    def commit_fixture(self):
        self.git("add", "--", ".")
        self.git("commit", "--quiet", "-m", "synthetic fixture")

    def snapshot(self):
        # Compare every regular file (including index, refs, logs, HEAD), and
        # index modification time. Exclude atime, which reads may update.
        files = {str(p.relative_to(self.repo)): p.read_bytes()
                 for p in self.repo.rglob("*") if p.is_file()}
        index = self.repo / ".git" / "index"
        return files, index.stat().st_mtime_ns if index.exists() else None

    def diff_readonly(self, cwd=None, **kwargs):
        before = self.snapshot()
        try:
            return gc.get_staged_diff(cwd=self.repo if cwd is None else cwd, **kwargs)
        finally:
            self.assertEqual(self.snapshot(), before)

    def test_initial_empty_repo(self):
        self.assertEqual(self.diff_readonly(), "")

    def test_initial_addition_no_head(self):
        self.write("new.py", "print('initial')\n")
        self.git("add", "--", "new.py")
        patch_text = self.diff_readonly()
        self.assertIn("new file mode", patch_text)
        self.assertIn("+print('initial')", patch_text)

    def test_staged_modification_excludes_unstaged_and_untracked(self):
        self.write("code.py", "original\n")
        self.commit_fixture()
        self.write("code.py", "staged version\n")
        self.git("add", "--", "code.py")
        self.write("code.py", "unstaged secret sentinel\n")
        self.write("untracked.txt", "untracked sentinel\n")
        diff = self.diff_readonly()
        self.assertIn("-original", diff)
        self.assertIn("+staged version", diff)
        self.assertNotIn("unstaged secret sentinel", diff)
        self.assertNotIn("untracked", diff)

    def test_only_unstaged_and_untracked(self):
        self.write("code.py", "original\n")
        self.commit_fixture()
        self.write("code.py", "unstaged\n")
        self.write("new.txt", "untracked\n")
        self.assertEqual(self.diff_readonly(), "")

    def test_intent_to_add_without_staged_content(self):
        self.write("intent.py", "not staged yet\n")
        self.git("add", "-N", "--", "intent.py")
        self.assertEqual(self.diff_readonly(), "")

    def test_staged_deletion(self):
        self.write("delete.cpp", "int x = 1;\n")
        self.commit_fixture()
        (self.repo / "delete.cpp").unlink()
        self.git("add", "-u", "--", "delete.cpp")
        diff = self.diff_readonly()
        self.assertIn("deleted file mode", diff)
        self.assertIn("-int x = 1;", diff)

    def test_subdirectory_retrieves_whole_repository(self):
        self.write("root.py", "root staged\n")
        self.write("sub/inside.py", "sub staged\n")
        self.git("add", "--", ".")
        # Force a config that would otherwise hide changes outside the cwd.
        self.git("config", "diff.relative", "true")
        diff = self.diff_readonly(self.repo / "sub")
        self.assertIn("+root staged", diff)
        self.assertIn("+sub staged", diff)

    def test_unicode_path_and_content(self):
        try:
            (self.repo / "ಕನ್ನಡ café").mkdir()
        except (OSError, UnicodeError) as exc:
            self.skipTest("Filesystem does not support Unicode directory names: " + type(exc).__name__)
        self.write("ಕನ್ನಡ café/main.py", "ಕನ್ನಡ हिंदी café 日本語\n")
        self.git("add", "--", ".")
        diff = self.diff_readonly(self.repo / "ಕನ್ನಡ café")
        self.assertIn("+ಕನ್ನಡ हिंदी café 日本語", diff)

    def test_invalid_utf8_real(self):
        self.write("bad.txt", b"bad \xff\n")
        self.git("add", "--", ".")
        with self.assertRaises(gc.GitDiffEncodingError):
            self.diff_readonly()

    def test_real_size_limit(self):
        self.write("large.txt", "x" * (256 * 1024) + "\n")
        self.git("add", "--", ".")
        with self.assertRaises(gc.GitDiffSizeError):
            self.diff_readonly()
        diff = self.diff_readonly(max_bytes=512 * 1024)
        size = len(diff.encode("utf-8"))
        self.assertEqual(self.diff_readonly(max_bytes=size), diff)
        with self.assertRaises(gc.GitDiffSizeError):
            self.diff_readonly(max_bytes=size - 1)

    def test_outside_repo_real(self):
        with self.assertRaises(gc.GitRepositoryError):
            gc.get_staged_diff(cwd=self.root)

    def test_external_diff_textconv_and_fsmonitor_disabled(self):
        self.write(".gitattributes", "*.txt diff=lgbtest\n")
        self.write("code.txt", "original\n")
        self.commit_fixture()
        self.write("code.txt", "staged\n")
        self.git("add", "--", "code.txt")
        self.git("config", "diff.external", "lgb-nonexistent-external-diff")
        self.git("config", "diff.lgbtest.textconv", "lgb-nonexistent-textconv")
        self.git("config", "core.fsmonitor", "lgb-nonexistent-fsmonitor")
        diff = self.diff_readonly()
        self.assertIn("+staged", diff)
        self.assertIn("-original", diff)

    def make_conflict(self):
        # Only isolated fixtures are changed; production remains read-only.
        self.write("a.py", "base\n")
        self.write("ordinary.py", "original\n")
        self.write("sub/keep.txt", "subdirectory\n")
        self.commit_fixture()
        self.git("branch", "lgb-side")
        self.write("a.py", "main version\n")
        self.commit_fixture()
        self.git("checkout", "--quiet", "lgb-side")
        self.write("a.py", "side version\n")
        self.commit_fixture()
        self.git("checkout", "--quiet", "-")
        result = subprocess.run(["git", "merge", "--no-edit", "lgb-side"],
                                cwd=self.repo, shell=False, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertTrue(self.git("ls-files", "--unmerged", "-z"))

    def test_unresolved_merge_conflict(self):
        self.make_conflict()
        with self.assertRaises(gc.GitUnmergedIndexError) as cm:
            self.diff_readonly()
        self.assertNotIn("a.py", str(cm.exception))
        self.assertIn("resolve conflicts manually", str(cm.exception))

    def test_unresolved_conflict_from_subdirectory(self):
        self.make_conflict()
        with self.assertRaises(gc.GitUnmergedIndexError):
            self.diff_readonly(self.repo / "sub")

    def test_mixed_staged_and_unresolved(self):
        self.make_conflict()
        self.write("ordinary.py", "staged ordinary text\n")
        self.git("add", "--", "ordinary.py")
        with self.assertRaises(gc.GitUnmergedIndexError):
            self.diff_readonly()

    def test_untracked_attributes_hide_staged_text(self):
        self.write("a.py", "original\n")
        self.commit_fixture()
        self.write("a.py", "staged text\n")
        self.git("add", "--", "a.py")
        self.assertIn("+staged text", self.diff_readonly())
        before = self.snapshot()[0][str(Path(".git/index"))]
        self.write(".gitattributes", "*.py -diff\n")
        self.assertEqual(self.snapshot()[0][str(Path(".git/index"))], before)
        self.assertIn(b"Binary files ", self.git("diff", "--cached", "--no-color"))
        with self.assertRaises(gc.GitIncompletePatchError):
            self.diff_readonly()

    def test_binary_only_staged_patch(self):
        self.write("binary.dat", b"\0\x01\xff")
        self.git("add", "--", "binary.dat")
        with self.assertRaises(gc.GitIncompletePatchError):
            self.diff_readonly()

    def test_mixed_text_and_binary_staged_patch(self):
        self.write("code.py", "ordinary text\n")
        self.write("binary with spaces.dat", b"\0\x01\xff")
        self.git("add", "--", ".")
        raw = self.git("diff", "--cached", "--no-color")
        self.assertIn(b"+ordinary text", raw)
        self.assertIn(b"Binary files ", raw)
        with self.assertRaises(gc.GitIncompletePatchError):
            self.diff_readonly()

    def test_nul_content_forced_into_text_patch_rejected(self):
        self.write(".gitattributes", "*.dat diff\n")
        self.commit_fixture()
        self.write("binary.dat", b"\0abc\n")
        self.git("add", "--", "binary.dat")
        raw = self.git("diff", "--cached", "--no-color")
        self.assertIn(b"+\0abc", raw)
        self.assertNotIn(b"Binary files ", raw)
        with self.assertRaises(gc.GitIncompletePatchError):
            self.diff_readonly()

    def test_metadata_only_binary_mode_change(self):
        self.write("binary.dat", b"\0abc")
        self.commit_fixture()
        self.git("update-index", "--chmod=+x", "binary.dat")
        diff = self.diff_readonly()
        self.assertIn("old mode 100644", diff)
        self.assertIn("new mode 100755", diff)
        self.assertNotIn("Binary files ", diff)

    def test_empty_file_addition_and_deletion(self):
        self.write("old.empty", b"")
        self.commit_fixture()
        (self.repo / "old.empty").unlink()
        self.write("new.empty", b"")
        self.git("add", "--", ".")
        diff = self.diff_readonly()
        self.assertIn("new file mode", diff)
        self.assertIn("deleted file mode", diff)
        self.assertNotIn("Binary files ", diff)

    def test_metadata_only_mode_change(self):
        self.write("script.py", "print('fixture')\n")
        self.commit_fixture()
        self.git("update-index", "--chmod=+x", "script.py")
        diff = self.diff_readonly()
        self.assertIn("old mode 100644", diff)
        self.assertIn("new mode 100755", diff)
        self.assertNotIn("@@", diff)

    def test_binary_summary_like_text_remains_reviewable(self):
        self.write("code.txt", "Binary files a/a and b/a differ\nold\nBinary files a/b and b/b differ\n* Unmerged path ordinary.py\n")
        self.commit_fixture()
        self.write("code.txt", "Binary files a/a and b/a differ\nnew\nBinary files a/c and b/c differ\n* Unmerged path ordinary.py\n")
        self.git("add", "--", "code.txt")
        diff = self.diff_readonly()
        self.assertIn(" Binary files a/a and b/a differ", diff)
        self.assertIn("-Binary files a/b and b/b differ", diff)
        self.assertIn("+Binary files a/c and b/c differ", diff)
        self.assertIn("+new", diff)
        self.assertIn(" * Unmerged path ordinary.py", diff)

    def test_real_cli_rejects_incomplete_index_before_inference(self):
        from contextlib import redirect_stdout, redirect_stderr
        import io
        from localgitbuddy import cli
        self.write("binary.dat", b"\0\x01")
        self.git("add", "--", "binary.dat")
        for kind in ("binary", "conflict"):
            if kind == "conflict":
                self.commit_fixture()
                self.make_conflict()
            for command in ("commit", "review"):
                with self.subTest(kind=kind, command=command):
                    out, err = io.StringIO(), io.StringIO()
                    before = self.snapshot()
                    with patch.object(cli, "get_staged_diff", side_effect=lambda: gc.get_staged_diff(cwd=self.repo)), \
                         patch.object(cli, "get_commit_messages") as commit, \
                         patch.object(cli, "run_code_review") as review, \
                         redirect_stdout(out), redirect_stderr(err):
                        status = cli.main([command])
                    self.assertEqual(status, 3)
                    self.assertEqual(out.getvalue(), "")
                    self.assertIn("Error:", err.getvalue())
                    self.assertNotIn("binary.dat", err.getvalue())
                    self.assertNotIn("a.py", err.getvalue())
                    commit.assert_not_called()
                    review.assert_not_called()
                    self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
