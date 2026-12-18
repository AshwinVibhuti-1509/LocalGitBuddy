"""CLI contract tests using synthetic staged data and mocked inference."""
from contextlib import redirect_stdout, redirect_stderr
import io
import unittest
from unittest.mock import patch

from localgitbuddy import cli, git_client as gc, ollama_client as oc

DIFF = "diff --git a/code.py b/code.py\n+print('synthetic')\n"
SECRET = "synthetic-secret-do-not-display"
SUGGESTIONS = [
    {"type": "feat", "msg": "add configuration support"},
    {"type": "fix", "msg": "handle missing input"},
    {"type": "refactor", "msg": "simplify parsing"},
]


class CLITests(unittest.TestCase):
    def setUp(self):
        for attr, target in (("git", "get_staged_diff"), ("commit", "get_commit_messages"),
                             ("review", "run_code_review")):
            p = patch.object(cli, target)
            setattr(self, attr, p.start())
            self.addCleanup(p.stop)
        self.git.return_value = DIFF
        self.commit.return_value = SUGGESTIONS
        self.review.return_value = []
        # Any CLI attempt to run a subprocess or prompt is a test failure.
        for target in ("subprocess.run", "subprocess.Popen", "builtins.input"):
            p = patch(target, side_effect=AssertionError("Forbidden side effect"))
            guard = p.start()
            self.addCleanup(p.stop)
            self.addCleanup(guard.assert_not_called)

    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def assert_no_calls(self):
        self.git.assert_not_called()
        self.commit.assert_not_called()
        self.review.assert_not_called()

    def test_no_command(self):
        code, out, err = self.invoke()
        self.assertEqual(code, 0)
        self.assertIn("usage:", out)
        self.assertIn("commit", out)
        self.assertIn("review", out)
        self.assertEqual(err, "")
        self.assert_no_calls()

    def test_help(self):
        for args in (("--help",), ("commit", "--help"), ("review", "--help")):
            with self.subTest(args=args):
                code, out, err = self.invoke(*args)
                self.assertEqual(code, 0)
                self.assertIn("usage:", out)
                self.assertIn("--model", out)
                self.assertEqual(err, "")
        self.assert_no_calls()

    def test_default_model(self):
        for command, inference in (("commit", self.commit), ("review", self.review)):
            with self.subTest(command=command):
                self.assertEqual(self.invoke(command)[0], 0)
                inference.assert_called_once_with(DIFF, model="codellama")

    def test_model_before_and_after_subcommand(self):
        for command, inference in (("commit", self.commit), ("review", self.review)):
            for args in (("--model", "qwen3.5:9b", command), (command, "--model", "qwen3.5:9b")):
                with self.subTest(args=args):
                    inference.reset_mock()
                    self.assertEqual(self.invoke(*args)[0], 0)
                    inference.assert_called_once_with(DIFF, model="qwen3.5:9b")

    def test_subcommand_model_wins(self):
        for command, inference in (("commit", self.commit), ("review", self.review)):
            with self.subTest(command=command):
                self.assertEqual(self.invoke("--model", "global", command, "--model", "local")[0], 0)
                inference.assert_called_once_with(DIFF, model="local")

    def test_invalid_model(self):
        for value in ("", "  ", SECRET+"\x1b", "a\n", "a\r", "a\x00", "a\x7f", "a\u202e", "a\ud800", "a\u2028"):
            for args in (("--model", value, "commit"), ("review", "--model", value)):
                with self.subTest(value=repr(value), args=args[0]):
                    code, out, err = self.invoke(*args)
                    self.assertEqual(code, 2)
                    self.assertIn("invalid arguments", err)
                    self.assertNotIn(SECRET, err)
        self.assert_no_calls()

    def test_invalid_command_unknown_option_missing_model(self):
        for args in ((SECRET,), ("commit", "--"+SECRET), ("review", "--model"), ("--mod", "x", "commit")):
            with self.subTest(args=args):
                code, out, err = self.invoke(*args)
                self.assertEqual(code, 2)
                self.assertIn("usage:", err)
                self.assertNotIn(SECRET, err)
        self.assert_no_calls()

    def test_numbered_commit_output(self):
        code, out, err = self.invoke("commit")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["1. feat: add configuration support", "2. fix: handle missing input", "3. refactor: simplify parsing"])
        self.assertEqual(err, "")
        self.git.assert_called_once_with()
        self.commit.assert_called_once_with(DIFF, model="codellama")
        self.review.assert_not_called()

    def test_empty_staged_changes_no_inference(self):
        for value in ("", " \n"):
            self.git.return_value = value
            for command in ("commit", "review"):
                with self.subTest(value=value, command=command):
                    code, out, err = self.invoke(command)
                    self.assertEqual(code, 0)
                    self.assertIn("No staged changes", out)
                    self.assertEqual(err, "")
        self.commit.assert_not_called()
        self.review.assert_not_called()

    def test_clean_review(self):
        code, out, err = self.invoke("review")
        self.assertEqual(code, 0)
        self.assertIn("no potential findings reported", out)
        self.assertIn("does not guarantee", out)
        self.assertEqual(err, "")
        self.git.assert_called_once_with()
        self.review.assert_called_once_with(DIFF, model="codellama")
        self.commit.assert_not_called()

    def test_review_findings(self):
        self.review.return_value = ["code.py: check divisor", "code.cpp: check pointer"]
        code, out, err = self.invoke("review")
        self.assertEqual(code, 1)
        self.assertIn("not confirmed defects", out)
        self.assertIn("- code.py: check divisor\n- code.cpp: check pointer", out)
        self.assertEqual(err, "")

    def test_git_failures(self):
        for cls in (gc.GitUnavailableError, gc.GitRepositoryError, gc.GitTimeoutError, gc.GitCommandError, gc.GitDiffSizeError, gc.GitDiffEncodingError):
            for command in ("commit", "review"):
                with self.subTest(cls=cls, command=command):
                    self.git.side_effect = cls(SECRET)
                    code, out, err = self.invoke(command)
                    self.assertEqual(code, 3)
                    self.assertEqual(out, "")
                    self.assertIn("Error:", err)
                    self.assertNotIn(SECRET, err)
        self.commit.assert_not_called()
        self.review.assert_not_called()

    def test_ollama_failures_never_clean_review(self):
        for cls in (oc.OllamaUnavailableError, oc.OllamaTimeoutError, oc.OllamaHTTPStatusError, oc.OllamaInvalidResponseError, oc.OllamaTransportError, oc.OllamaInputError, oc.OllamaGeneratedResponseError):
            for command, inference in (("commit", self.commit), ("review", self.review)):
                with self.subTest(cls=cls, command=command):
                    inference.side_effect = cls(SECRET)
                    code, out, err = self.invoke(command)
                    self.assertEqual(code, 3)
                    self.assertEqual(out, "")
                    self.assertIn("Error:", err)
                    self.assertNotIn(SECRET, err)

    def test_keyboard_interrupt(self):
        for source in (self.git, self.commit, self.review):
            with self.subTest(source=source):
                source.side_effect = KeyboardInterrupt
                code, out, err = self.invoke("review" if source is self.review else "commit")
                self.assertEqual(code, 130)
                self.assertEqual(out, "")
                self.assertIn("interrupted", err)
                source.side_effect = None

    def test_unexpected_error_sanitized(self):
        self.review.side_effect = ValueError(SECRET)
        code, out, err = self.invoke("review")
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertEqual(err, "Error: Unexpected operational failure.\n")

    def test_unicode_exact_and_model_order(self):
        self.commit.return_value = [{"type": "fix", "msg": "ಕನ್ನಡ café"}, {"type": "refactor", "msg": "हिंदी"}, {"type": "feat", "msg": "👩‍💻"}]
        self.review.return_value = ["日本.py: ಕನ್ನಡ café 👩‍💻"]
        code, out, err = self.invoke("commit")
        self.assertEqual(code, 0)
        self.assertEqual(out, "1. fix: ಕನ್ನಡ café\n2. refactor: हिंदी\n3. feat: 👩‍💻\n")
        code, out, err = self.invoke("review")
        self.assertEqual(code, 1)
        self.assertIn("日本.py: ಕನ್ನಡ café 👩‍💻", out)

    def test_restricted_terminal_encoding(self):
        self.commit.return_value = [{"type": "feat", "msg": "café ಕನ್ನಡ"}, *SUGGESTIONS[1:]]
        self.review.return_value = ["日本.py: 👩‍💻"]
        for command, expected_status, expected in (("commit", 0, "caf\\xe9 \\u0c95"), ("review", 1, "\\u65e5\\u672c.py: \\U0001f469\\u200d\\U0001f4bb")):
            raw = io.BytesIO()
            out = io.TextIOWrapper(raw, encoding="ascii", errors="strict")
            with self.subTest(command=command), redirect_stdout(out), redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main([command]), expected_status)
                out.flush()
                self.assertIn(expected, raw.getvalue().decode("ascii"))
            out.detach()

    def test_index_coverage_errors_never_infer(self):
        for cls, expected in ((gc.GitUnmergedIndexError, "resolve conflicts manually"),
                              (gc.GitIncompletePatchError, "complete source coverage is unavailable")):
            for command in ("commit", "review"):
                with self.subTest(cls=cls, command=command):
                    self.git.reset_mock()
                    self.git.side_effect = cls(SECRET)
                    code, out, err = self.invoke(command)
                    self.assertEqual(code, 3)
                    self.assertEqual(out, "")
                    self.assertIn(expected, err)
                    self.assertNotIn(SECRET, err)
                    self.git.assert_called_once_with()
        self.commit.assert_not_called()
        self.review.assert_not_called()

    def test_invisible_model_names_rejected(self):
        for value in ("\u2800", "\u115f", "\u1160", "\u3164", "\uffa0",
                      "\u0301", "\u034f", "\ufe0f", "\U000e0100", "\U000e01ef",
                      " \u2800\u3164\u0301\ufe0f ", "\u200d\u2800", "\u200c\u3164"):
            for command in ("commit", "review"):
                for args in (("--model", value, command), (command, "--model", value)):
                    with self.subTest(value=repr(value), args=args):
                        code, out, err = self.invoke(*args)
                        self.assertEqual(code, 2)
                        self.assertEqual(out, "")
                        self.assertIn("invalid arguments", err)
        self.assert_no_calls()

    def test_valid_model_names_preserved(self):
        for model in ("codellama", "qwen3.5:9b", "namespace/my-model:latest", "café-model"):
            for command, inference in (("commit", self.commit), ("review", self.review)):
                for args in (("--model", model, command), (command, "--model", model)):
                    with self.subTest(args=args):
                        inference.reset_mock()
                        self.assertEqual(self.invoke(*args)[0], 0)
                        inference.assert_called_once_with(DIFF, model=model)


if __name__ == "__main__":
    unittest.main()
