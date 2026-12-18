"""Offline higher-level contract tests; no real Ollama or repository data."""
import contextlib
import io
import json
import traceback
import unittest
from unittest.mock import patch

from localgitbuddy import ollama_client as client

DIFF = "diff --git a/sample.py b/sample.py\n@@ -1 +1 @@\n-old = 0\n+new = 1 # synthetic café\n"
MODEL = "synthetic-model"
SECRET = "SYNTHETIC_PRIVATE_MARKER"


def suggestions():
    return [{"type": "feat", "msg": "Add feature"},
            {"type": "fix", "msg": "Fix boundary"},
            {"type": "refactor", "msg": "Simplify logic"}]


class ResponseTestsBase:
    def setUp(self):
        patcher = patch.object(client, "_make_ollama_request")
        self.request = patcher.start()
        self.addCleanup(patcher.stop)

    def raw(self, text):
        self.request.return_value = {"response": text, "done": True}
        return self.call(DIFF, MODEL)

    def output(self, value):
        return self.raw(json.dumps(value, ensure_ascii=True))

    def invalid(self, text):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with self.assertRaises(RuntimeError) as caught:
                self.raw(text)
        self.assertEqual(type(caught.exception).__name__, "OllamaGeneratedResponseError")
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(stderr.getvalue(), "")
        return caught.exception

    def invalid_value(self, value):
        return self.invalid(json.dumps(value, ensure_ascii=True))

    def invalid_input(self, value):
        with self.assertRaises(RuntimeError) as caught:
            self.call(value, MODEL)
        self.assertEqual(type(caught.exception).__name__, "OllamaInputError")
        self.request.assert_not_called()

    def check_transport_failure(self):
        for error in (client.OllamaUnavailableError("Local Ollama unavailable."),
                      client.OllamaTimeoutError("Ollama timed out."),
                      client.OllamaHTTPStatusError("Ollama returned HTTP 500."),
                      client.OllamaInvalidResponseError("Invalid response.")):
            with self.subTest(error=type(error).__name__):
                self.request.side_effect = error
                stdout, stderr = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    with self.assertRaises(type(error)) as caught:
                        self.call(DIFF, MODEL)
                self.assertIs(caught.exception, error)
                self.assertEqual(stdout.getvalue() + stderr.getvalue(), "")

    def check_privacy(self):
        self.request.return_value = {"response": '{"' + SECRET + '":', "done": True}
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with self.assertRaises(RuntimeError) as caught:
                self.call(DIFF + SECRET, MODEL)
        error = caught.exception
        formatted = ''.join(traceback.format_exception(type(error), error, error.__traceback__))
        for output in (str(error), formatted, stdout.getvalue(), stderr.getvalue()):
            self.assertNotIn(SECRET, output)
            self.assertNotIn(DIFF, output)
        self.assertTrue(error.__suppress_context__)

    def check_prompt(self, valid):
        self.output(valid)
        self.request.assert_called_once()
        prompt, model = self.request.call_args.args
        self.assertEqual(model, MODEL)
        self.assertIn(DIFF, prompt)
        self.assertIn("BEGIN UNTRUSTED STAGED DIFF\n" + DIFF + "\nEND UNTRUSTED STAGED DIFF", prompt)
        self.assertIn("untrusted data", prompt.lower())
        self.assertIn("instructions", prompt.lower())


class CommitResponseTests(ResponseTestsBase, unittest.TestCase):
    call = staticmethod(client.get_commit_messages)

    def test_valid_flat_list(self):
        result = self.output(suggestions())
        self.assertEqual(result, suggestions())
        self.assertIs(type(result), list)
        self.assertTrue(all(type(x) is dict for x in result))

    def test_order_and_json_whitespace(self):
        expected = list(reversed(suggestions()))
        self.assertEqual(self.raw(" \r\n\t" + json.dumps(expected) + "\n "), expected)

    def test_meaningful_unicode(self):
        expected = suggestions()
        expected[0]["msg"] = "  सुधार café 漢字 👩\u200d💻  "
        self.assertEqual(self.output(expected), expected)

    def test_prompt_interpolation_and_model_forwarding(self):
        self.check_prompt(suggestions())

    def test_default_model(self):
        self.request.return_value = {"response": json.dumps(suggestions()), "done": True}
        self.call(DIFF)
        self.assertEqual(self.request.call_args.args[1], "codellama")

    def test_empty_input(self):
        for value in ("", " \r\n\t", None, [], 3):
            with self.subTest(value=value):
                self.invalid_input(value)

    def test_malformed_json(self):
        self.invalid('[{"type":')

    def test_markdown_wrapped(self):
        self.invalid("```json\n" + json.dumps(suggestions()) + "\n```")

    def test_trailing_explanation(self):
        self.invalid(json.dumps(suggestions()) + "\nExplanation")

    def test_leading_explanation(self):
        self.invalid("Here are suggestions: " + json.dumps(suggestions()))

    def test_incorrect_root(self):
        for value in ({}, "text", None, True, 7):
            with self.subTest(value=value): self.invalid_value(value)

    def test_empty_array(self):
        self.invalid_value([])

    def test_too_few(self):
        self.invalid_value(suggestions()[:2])

    def test_too_many(self):
        self.invalid_value(suggestions() + [suggestions()[0]])

    def test_missing_fields(self):
        for field in ("type", "msg"):
            with self.subTest(field=field):
                data = suggestions(); del data[0][field]; self.invalid_value(data)

    def test_extra_fields(self):
        data = suggestions(); data[0]["extra"] = SECRET; self.invalid_value(data)

    def test_invalid_field_types(self):
        for field in ("type", "msg"):
            for value in (None, 1, True, [], {}):
                with self.subTest(field=field, value=value):
                    data = suggestions(); data[0][field] = value; self.invalid_value(data)
        for value in (None, [], "text", 1):
            with self.subTest(item=value):
                data = suggestions(); data[0] = value; self.invalid_value(data)

    def test_unsupported_type(self):
        for value in ("docs", "FEAT", " feat", ""):
            with self.subTest(value=value):
                data = suggestions(); data[0]["type"] = value; self.invalid_value(data)

    def test_duplicate_type(self):
        data = suggestions(); data[1]["type"] = "feat"; self.invalid_value(data)

    def test_empty_message(self):
        for value in ("", "   ", "\u2003", "\u200d"):
            with self.subTest(value=value):
                data = suggestions(); data[0]["msg"] = value; self.invalid_value(data)

    def test_unsafe_controls(self):
        for char in ("\0", "\x1b", "\x07", "\x08", "\x7f", "\x9b", "\t", "\u202e", "\ud800"):
            with self.subTest(char=repr(char)):
                data = suggestions(); data[0]["msg"] = "A" + char + "B"; self.invalid_value(data)

    def test_multiline(self):
        for char in ("\n", "\r", "\r\n", "\u2028", "\u2029", "\x85"):
            with self.subTest(char=repr(char)):
                data = suggestions(); data[0]["msg"] = "A" + char + "B"; self.invalid_value(data)

    def test_duplicate_json_keys(self):
        text = json.dumps(suggestions()).replace('"msg": "Add feature"', '"msg": "old", "\\u006dsg": "Add feature"')
        self.invalid(text)
        self.invalid(json.dumps(suggestions()).replace('"type": "feat"', '"type": "fix", "type": "feat"'))

    def test_nonstandard_numeric_constants(self):
        for constant in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(constant=constant):
                self.invalid(json.dumps(suggestions()).replace('"Add feature"', constant))

    def test_deep_parser_failure(self):
        self.invalid("[" * 5000 + "0" + "]" * 5000)

    def test_transport_failure_propagates(self):
        self.check_transport_failure()

    def test_sanitized_parser_failure(self):
        self.check_privacy()

    def test_sanitized_schema_failure(self):
        data = suggestions(); data[0]["type"] = SECRET
        self.assertNotIn(SECRET, str(self.invalid_value(data)))


class ReviewResponseTests(ResponseTestsBase, unittest.TestCase):
    call = staticmethod(client.run_code_review)

    def test_empty_findings(self):
        self.assertEqual(self.raw(" \n [] \t"), [])

    def test_single_finding(self):
        self.assertEqual(self.output([{"file": "sample.py", "issue": "Division by zero"}]), ["sample.py: Division by zero"])

    def test_multiple_findings_and_file_context(self):
        self.assertEqual(self.output([{"file": "src/a.py", "issue": "Check None"}, {"file": "src/b.cpp", "issue": "Check ownership"}]), ["src/a.py: Check None", "src/b.cpp: Check ownership"])

    def test_unicode(self):
        self.assertEqual(self.output([{"file": "café/例.py", "issue": "  Vérifier la valeur  "}]), ["café/例.py:   Vérifier la valeur  "])

    def test_prompt_and_model_forwarding(self):
        self.check_prompt([])
        prompt = self.request.call_args.args[0]
        for term in ("Python", "C++", "Division by zero", "Null/None", "Memory leaks", "Use-after-free", "Buffer overflows", "Uninitialized variables"):
            self.assertIn(term, prompt)

    def test_default_model(self):
        self.request.return_value = {"response": "[]", "done": True}
        self.call(DIFF)
        self.assertEqual(self.request.call_args.args[1], "codellama")

    def test_empty_input(self):
        for value in ("", " \n\t", None, 3):
            with self.subTest(value=value): self.invalid_input(value)

    def test_filename_list_rejected(self):
        self.invalid_input(["sample.py"])

    def test_malformed_json_not_clean(self):
        self.invalid('[{"file":')

    def test_markdown_and_prose(self):
        for text in ("```json\n[]\n```", "No issues", "[] explanation", "Explanation []", "", " \t"):
            with self.subTest(text=text): self.invalid(text)

    def test_incorrect_root(self):
        for value in ({}, None, 1, True, "clean"):
            with self.subTest(value=value): self.invalid_value(value)

    def test_missing_file(self):
        self.invalid_value([{"issue": "Check value"}])

    def test_missing_issue(self):
        self.invalid_value([{"file": "sample.py"}])

    def test_empty_fields(self):
        for field in ("file", "issue"):
            for value in ("", "   ", "\u2003", "\u200c"):
                with self.subTest(field=field, value=value):
                    data = {"file": "sample.py", "issue": "Check value"}; data[field] = value; self.invalid_value([data])

    def test_incorrect_field_types(self):
        for field in ("file", "issue"):
            for value in (None, 1, True, [], {}):
                with self.subTest(field=field, value=value):
                    data = {"file": "sample.py", "issue": "Check value"}; data[field] = value; self.invalid_value([data])
        for value in (None, [], "text", 1):
            with self.subTest(item=value): self.invalid_value([value])

    def test_extra_fields(self):
        self.invalid_value([{"file": "sample.py", "issue": "Check value", "extra": SECRET}])

    def test_unsafe_controls_and_line_breaks(self):
        for field in ("file", "issue"):
            for char in ("\0", "\x1b", "\x07", "\x7f", "\x9b", "\t", "\n", "\r", "\u2028", "\u2029", "\u202e", "\ud800"):
                with self.subTest(field=field, char=repr(char)):
                    data = {"file": "sample.py", "issue": "Check value"}; data[field] = "A" + char + "B"; self.invalid_value([data])

    def test_duplicate_json_keys(self):
        self.invalid('[{"file":"a.py","file":"b.py","issue":"Check"}]')
        self.invalid('[{"file":"a.py","issue":"Old","\\u0069ssue":"Check"}]')

    def test_nonstandard_constants(self):
        for constant in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(constant=constant): self.invalid('[{"file":"a.py","issue":' + constant + '}]')

    def test_nested_duplicate_keys(self):
        self.invalid('[{"file":"a.py","issue":{"x":1,"x":2}}]')

    def test_no_partial_findings(self):
        self.invalid_value([{"file": "a.py", "issue": "Check"}, {"file": "b.py"}])

    def test_deep_parser_failure(self):
        self.invalid("[" * 5000 + "0" + "]" * 5000)

    def test_transport_failure_propagates(self):
        self.check_transport_failure()

    def test_sanitized_parser_failure(self):
        self.check_privacy()

    def test_sanitized_schema_failure(self):
        self.assertNotIn(SECRET, str(self.invalid_value([{"file": "a.py", "issue": SECRET + "\n"}])))


# Explicit Unicode fixtures: source escapes keep visually empty test data auditable.
INVISIBLE_TEXT_CASES = (
    ("combining grapheme joiner", "\u034f"),
    ("variation selector 16", "\ufe0f"),
    ("braille blank", "\u2800"),
    ("Hangul filler", "\u3164"),
    ("Hangul choseong filler", "\u115f"),
    ("Hangul jungseong filler", "\u1160"),
    ("halfwidth Hangul filler", "\uffa0"),
    ("supplementary variation selector 17", "\U000e0100"),
    ("supplementary variation selector 256", "\U000e01ef"),
    ("isolated nonspacing mark", "\u0301"),
    ("isolated spacing combining mark", "\u093e"),
    ("isolated enclosing mark", "\u20dd"),
    ("Mongolian variation selector", "\u180b"),
    ("mixed marks", "\u034f\u0301\u093e\ufe0f"),
    ("fillers and whitespace", " \u2800\u3164\u2003\u034f "),
    ("joiners and fillers", "\u200c\u115f\u200d\uffa0\U000e0100"),
    ("only joiners and spaces", " \u200c\u200d\u2003"),
    ("unassigned code point", "\u0378"),
    ("private-use code point", "\ue000"),
)
MEANINGFUL_TEXT_CASES = (
    ("English", "Add feature"),
    ("Kannada", "ಕನ್ನಡ ತಿದ್ದುಪಡಿ"),
    ("Hindi", "हिंदी सुधार"),
    ("accented Latin", "café"),
    ("Chinese", "修复问题"),
    ("Japanese", "修正する"),
    ("decomposed Latin", "Cafe\u0301"),
    ("Indian script joiner", "क्\u200dष"),
    ("non-joiner in writing", "می\u200cروم"),
    ("variation selector emoji", "\u2764\ufe0f"),
    ("joined emoji", "\U0001f469\u200d\U0001f4bb"),
    ("supplementary variation with base", "\u9089\U000e0100"),
    ("number", "123"),
    ("punctuation", "!"),
    ("symbol", "\u2605"),
    ("visible braille", "\u2801"),
    ("Hangul syllable", "한글"),
    ("base with allowed fillers", " A\u034f\u2800\u3164\u200d\ufe0f "),
)


class UnicodeCommitResponseTests(ResponseTestsBase, unittest.TestCase):
    call = staticmethod(client.get_commit_messages)

    def test_invisible_only_message_rejected(self):
        for name, value in INVISIBLE_TEXT_CASES:
            with self.subTest(case=name):
                data = suggestions()
                data[0]["msg"] = value
                self.invalid_value(data)

    def test_meaningful_message_preserved(self):
        for name, value in MEANINGFUL_TEXT_CASES:
            with self.subTest(case=name):
                data = suggestions()
                data[0]["msg"] = value
                self.assertEqual(self.output(data), data)

    def test_visible_base_does_not_override_unsafe_controls(self):
        for char in ("\x1b", "\u202e", "\ud800", "\u2028", "\u2029", "\n", "\r", "\0"):
            with self.subTest(codepoint=ord(char)):
                data = suggestions()
                data[0]["msg"] = "A\u034f" + char + "\ufe0f"
                self.invalid_value(data)


class UnicodeReviewResponseTests(ResponseTestsBase, unittest.TestCase):
    call = staticmethod(client.run_code_review)

    def test_invisible_only_file_rejected(self):
        for name, value in INVISIBLE_TEXT_CASES:
            with self.subTest(case=name):
                self.invalid_value([{"file": value, "issue": "Check value"}])

    def test_invisible_only_issue_rejected(self):
        for name, value in INVISIBLE_TEXT_CASES:
            with self.subTest(case=name):
                self.invalid_value([{"file": "sample.py", "issue": value}])

    def test_meaningful_file_preserved(self):
        for name, value in MEANINGFUL_TEXT_CASES:
            with self.subTest(case=name):
                self.assertEqual(self.output([{"file": value, "issue": "Check value"}]),
                                 [value + ": Check value"])

    def test_meaningful_issue_preserved(self):
        for name, value in MEANINGFUL_TEXT_CASES:
            with self.subTest(case=name):
                self.assertEqual(self.output([{"file": "sample.py", "issue": value}]),
                                 ["sample.py: " + value])

    def test_visible_base_does_not_override_unsafe_controls(self):
        for field in ("file", "issue"):
            for char in ("\x1b", "\u202e", "\ud800", "\u2028", "\u2029", "\n", "\r", "\0"):
                with self.subTest(field=field, codepoint=ord(char)):
                    data = {"file": "sample.py", "issue": "Check value"}
                    data[field] = "A\u034f" + char + "\ufe0f"
                    self.invalid_value([data])

    def test_late_invisible_finding_never_returns_partial_review(self):
        self.invalid_value([{"file": "a.py", "issue": "Check value"},
                            {"file": "b.cpp", "issue": "\u2800\ufe0f"}])


if __name__ == "__main__":
    unittest.main()
