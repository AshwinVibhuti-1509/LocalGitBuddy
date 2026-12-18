"""Offline transport regression tests; all payloads are synthetic."""
import http.client
import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from localgitbuddy import ollama_client as client


def envelope_bytes(**overrides):
    envelope = {"response": "  valid text \n", "done": True, "extra": 42}
    envelope.update(overrides)
    return json.dumps(envelope).encode("utf-8")


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.patcher = patch.object(client.http.client, "HTTPConnection")
        self.constructor = self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.connection = self.constructor.return_value
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.response.length = 0
        self.response.read.return_value = envelope_bytes()

    def request(self, **kwargs):
        return client._make_ollama_request("synthetic: café 漢字", "test-model", **kwargs)

    def assert_invalid(self, body):
        self.response.read.return_value = body
        with self.assertRaises(client.OllamaInvalidResponseError):
            self.request()
        self.connection.close.assert_called_once()
        self.response.close.assert_called_once()

    def test_http_request(self):
        self.request()
        self.constructor.assert_called_once_with("127.0.0.1", 11434, timeout=120.0)
        args, kwargs = self.connection.request.call_args
        self.assertEqual(args, ("POST", "/api/generate"))
        self.assertEqual(kwargs["headers"], {"Content-Type": "application/json"})
        self.assertIsInstance(kwargs["body"], bytes)
        self.assertEqual(json.loads(kwargs["body"].decode("utf-8")), {
            "model": "test-model", "prompt": "synthetic: café 漢字",
            "stream": False, "options": {"temperature": 0.7},
        })
        self.assertIs(json.loads(kwargs["body"])["stream"], False)
        self.response.read.assert_called_once_with(4 * 1024 * 1024 + 1)

    def test_custom_timeout(self):
        self.request(timeout=0.1)
        self.constructor.assert_called_once_with("127.0.0.1", 11434, timeout=0.1)

    def test_invalid_timeouts(self):
        for value in (0, -1, float("inf"), float("nan"), True, None, "10"):
            with self.subTest(value=value):
                with self.assertRaises(client.OllamaTransportError):
                    self.request(timeout=value)
        self.constructor.assert_not_called()

    def test_success_preserves_envelope_and_text(self):
        self.assertEqual(self.request(), json.loads(envelope_bytes()))

    def test_non_object(self):
        self.assert_invalid(b'[]')

    def test_missing_response(self):
        self.assert_invalid(b'{"done": true}')

    def test_wrong_response_type(self):
        self.assert_invalid(envelope_bytes(response=123))

    def test_empty_response(self):
        self.assert_invalid(envelope_bytes(response=""))

    def test_whitespace_response(self):
        self.assert_invalid(envelope_bytes(response=" \t\n"))

    def test_missing_done(self):
        self.assert_invalid(b'{"response": "text"}')

    def test_false_done(self):
        self.assert_invalid(envelope_bytes(done=False))

    def test_integer_done(self):
        self.assert_invalid(envelope_bytes(done=1))

    def test_error_property(self):
        self.assert_invalid(envelope_bytes(error=None))

    def test_malformed_json(self):
        self.assert_invalid(b'{"response":')

    def test_non_json_numeric_constant(self):
        self.assert_invalid(b'{"response":"text","done":true,"extra":NaN}')

    def test_socket_timeout_overflow_sanitized(self):
        self.connection.request.side_effect = OverflowError("synthetic secret")
        with self.assertRaises(client.OllamaTransportError) as caught:
            self.request(timeout=1e100)
        self.assertNotIn("synthetic secret", str(caught.exception))
        self.connection.close.assert_called_once()

    def test_invalid_utf8(self):
        self.assert_invalid(b'\xff')

    def assert_status(self, status):
        self.response.status = status
        with self.assertRaises(client.OllamaHTTPStatusError) as caught:
            self.request()
        self.assertIn(str(status), str(caught.exception))
        self.response.read.assert_not_called()
        self.response.close.assert_called_once()
        self.connection.close.assert_called_once()
        return str(caught.exception)

    def test_http_400(self):
        self.assert_status(400)

    def test_http_404(self):
        self.assertIn("model or endpoint may be unavailable", self.assert_status(404))

    def test_http_500(self):
        self.assert_status(500)

    def test_redirect_rejected(self):
        self.assert_status(302)
        self.connection.request.assert_called_once()
        self.constructor.assert_called_once()

    def test_connection_refused(self):
        self.connection.request.side_effect = ConnectionRefusedError("synthetic secret")
        with self.assertRaises(client.OllamaUnavailableError):
            self.request()
        self.connection.close.assert_called_once()

    def test_connection_timeout(self):
        self.connection.request.side_effect = socket.timeout("synthetic secret")
        with self.assertRaises(client.OllamaTimeoutError):
            self.request()
        self.connection.close.assert_called_once()

    def test_read_timeout(self):
        self.response.read.side_effect = socket.timeout("synthetic secret")
        with self.assertRaises(client.OllamaTimeoutError):
            self.request()
        self.response.close.assert_called_once()
        self.connection.close.assert_called_once()

    def test_other_os_error(self):
        self.connection.getresponse.side_effect = OSError("synthetic secret")
        with self.assertRaises(client.OllamaUnavailableError):
            self.request()
        self.connection.close.assert_called_once()

    def test_incomplete_http_exception(self):
        self.response.read.side_effect = http.client.IncompleteRead(b"synthetic secret")
        with self.assertRaises(client.OllamaInvalidResponseError):
            self.request()
        self.response.close.assert_called_once()
        self.connection.close.assert_called_once()

    def test_silent_short_content_length(self):
        self.response.length = 1
        self.assert_invalid(envelope_bytes())

    def test_exact_boundary(self):
        base = envelope_bytes()
        body = base + b" " * (client.MAX_RESPONSE_BYTES - len(base))
        self.response.read.return_value = body
        self.assertEqual(self.request(), json.loads(base))

    def test_oversize(self):
        base = envelope_bytes()
        self.assert_invalid(base + b" " * (client.MAX_RESPONSE_BYTES + 1 - len(base)))

    def test_success_cleanup(self):
        self.request()
        self.response.close.assert_called_once()
        self.connection.close.assert_called_once()

    def test_failure_cleanup(self):
        self.assert_invalid(b"null")

    def test_cleanup_error_does_not_mask_primary_failure(self):
        self.response.close.side_effect = OSError("synthetic secret")
        self.connection.close.side_effect = OSError("synthetic secret")
        self.assert_invalid(b"null")

    def test_sensitive_http_body_not_read_or_exposed(self):
        self.response.read.return_value = b"synthetic private diff"
        self.assertNotIn("synthetic private diff", self.assert_status(500))

    def test_sensitive_underlying_error_not_exposed(self):
        self.connection.request.side_effect = OSError("synthetic private diff")
        with self.assertRaises(client.OllamaUnavailableError) as caught:
            self.request()
        self.assertNotIn("synthetic private diff", str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)

    def test_sensitive_json_error_not_exposed(self):
        self.response.read.return_value = b'{"response":"synthetic private diff"'
        with self.assertRaises(client.OllamaInvalidResponseError) as caught:
            self.request()
        self.assertNotIn("synthetic private diff", str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)

    def test_request_encoding_error_sanitized(self):
        with self.assertRaises(client.OllamaTransportError) as caught:
            client._make_ollama_request("\ud800", "test")
        self.assertTrue(caught.exception.__suppress_context__)
        self.constructor.assert_not_called()


class LoopbackTests(unittest.TestCase):
    def run_server_case(self, mode):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                received.append((self.path, self.headers.get("Content-Type"),
                                 json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                body = envelope_bytes()
                self.send_response(200)
                if mode in ("chunked", "negative_chunk", "oversize_chunked", "exact_chunked", "truncated_trailer"):
                    self.send_header("Transfer-Encoding", "chunked")
                elif mode == "truncated_chunked":
                    self.send_header("Transfer-Encoding", "chunked")
                elif mode == "truncated":
                    self.send_header("Content-Length", str(len(body) + 10))
                elif mode == "exact":
                    body += b" " * (client.MAX_RESPONSE_BYTES - len(body))
                    self.send_header("Content-Length", str(len(body)))
                elif mode == "oversize":
                    body += b" " * (client.MAX_RESPONSE_BYTES + 1 - len(body))
                    self.send_header("Content-Length", str(len(body)))
                elif mode == "normal":
                    self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if mode == "negative_chunk":
                    self.wfile.write(b"-1\r\n" + body + b"\r\n0\r\n\r\n")
                elif mode in ("oversize_chunked", "exact_chunked"):
                    size = client.MAX_RESPONSE_BYTES + (mode == "oversize_chunked")
                    body += b" " * (size - len(body))
                    self.wfile.write(("%x\r\n" % len(body)).encode() + body + b"\r\n0\r\n\r\n")
                elif mode == "truncated_trailer":
                    self.wfile.write(("%x\r\n" % len(body)).encode() + body + b"\r\n0\r\n")
                elif mode == "chunked":
                    self.wfile.write(("%x\r\n" % len(body)).encode() + body + b"\r\n0\r\n\r\n")
                elif mode == "truncated_chunked":
                    self.wfile.write(("%x\r\n" % (len(body) + 10)).encode() + body)
                else:
                    self.wfile.write(body)

        try:
            server = HTTPServer(("127.0.0.1", 0), Handler)
        except OSError:
            self.skipTest("IPv4 loopback socket binding unavailable")
        with server:
            worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01},
                                      daemon=True)
            worker.start()
            try:
                with patch.object(client, "OLLAMA_PORT", server.server_port):
                    if mode in ("truncated", "truncated_chunked", "oversize", "negative_chunk", "oversize_chunked", "truncated_trailer"):
                        with self.assertRaises(client.OllamaInvalidResponseError):
                            client._make_ollama_request("synthetic", "test", timeout=3)
                    else:
                        self.assertEqual(client._make_ollama_request("synthetic", "test", timeout=3),
                                         json.loads(envelope_bytes()))
                self.assertEqual(received, [("/api/generate", "application/json", {
                    "model": "test", "prompt": "synthetic", "stream": False,
                    "options": {"temperature": 0.7},
                })])
            finally:
                server.shutdown()
                worker.join(timeout=3)

    def test_real_content_length(self):
        self.run_server_case("normal")

    def test_real_chunked(self):
        self.run_server_case("chunked")

    def test_real_truncated_trailer(self):
        self.run_server_case("truncated_trailer")

    def test_real_negative_chunk(self):
        self.run_server_case("negative_chunk")

    def test_real_exact_chunked(self):
        self.run_server_case("exact_chunked")

    def test_real_oversize_chunked(self):
        self.run_server_case("oversize_chunked")

    def test_real_close_delimited(self):
        self.run_server_case("close_delimited")

    def test_real_truncated_content_length(self):
        self.run_server_case("truncated")

    def test_real_truncated_chunked(self):
        self.run_server_case("truncated_chunked")

    def test_real_exact_boundary(self):
        self.run_server_case("exact")

    def test_real_oversize(self):
        self.run_server_case("oversize")


class FramingRegressionTests(unittest.TestCase):
    """Raw synthetic HTTP responses exercise actual stdlib framing paths."""

    def run_wire_case(self, headers, wire_body, *, expected=None, invalid=False):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                received.append(self.path)
                self.rfile.read(int(self.headers["Content-Length"]))
                wire = (b"HTTP/1.1 200 OK\r\nConnection: close\r\n" +
                        b"".join(name + b": " + value + b"\r\n"
                                 for name, value in headers) + b"\r\n" + wire_body)
                try:
                    self.wfile.write(wire)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # Early rejection may close the client socket.
                self.close_connection = True

        try:
            server = HTTPServer(("127.0.0.1", 0), Handler)
        except OSError:
            self.skipTest("IPv4 loopback socket binding unavailable")
        with server:
            worker = threading.Thread(target=server.serve_forever,
                                      kwargs={"poll_interval": 0.01}, daemon=True)
            worker.start()
            try:
                with patch.object(client, "OLLAMA_PORT", server.server_port):
                    if invalid:
                        with self.assertRaises(client.OllamaInvalidResponseError):
                            client._make_ollama_request("synthetic", "test", timeout=3)
                    else:
                        self.assertEqual(
                            client._make_ollama_request("synthetic", "test", timeout=3),
                            json.loads(envelope_bytes()) if expected is None else expected,
                        )
                self.assertEqual(received, ["/api/generate"])
            finally:
                server.shutdown()
                worker.join(timeout=3)

    def chunk_case(self, *, token=None, line_end=b"\r\n", delimiter=b"\r\n",
                   invalid=False):
        body = envelope_bytes()
        if token is None:
            token = format(len(body), "x").encode("ascii")
        self.run_wire_case([(b"Transfer-Encoding", b"chunked")],
                           token + line_end + body + delimiter + b"0\r\n\r\n",
                           invalid=invalid)

    def test_invalid_chunk_data_delimiter(self):
        self.chunk_case(delimiter=b"XX", invalid=True)

    def test_bare_lf_chunk_size_line(self):
        self.chunk_case(line_end=b"\n", invalid=True)

    def test_positive_signed_chunk_size(self):
        self.chunk_case(token=b"+%x" % len(envelope_bytes()), invalid=True)

    def test_other_invalid_chunk_size_tokens(self):
        token = b"%x" % len(envelope_bytes())
        for malformed in (b"0x" + token, b"0_" + token, b" " + token,
                          token + b" ", b"xyz", b""):
            with self.subTest(token=malformed):
                self.chunk_case(token=malformed, invalid=True)

    def test_valid_hexadecimal_chunk_sizes(self):
        body = envelope_bytes()
        # Split into two chunks, use upper/lowercase hex, leading zeros,
        # and a multi-zero terminating chunk.
        first, second = body[:15], body[15:]
        wire = (b"000%X\r\n" % len(first) + first + b"\r\n" +
                b"%x\r\n" % len(second) + second + b"\r\n00\r\n\r\n")
        self.run_wire_case([(b"Transfer-Encoding", b"chunked")], wire)

    def test_valid_chunk_extensions(self):
        body = envelope_bytes()
        wire = (b'%x ; name="quoted;value";flag\r\n' % len(body) + body +
                b"\r\n0;end=yes\r\nX-Synthetic: value\r\n\r\n")
        self.run_wire_case([(b"Transfer-Encoding", b"chunked")], wire)

    def length_case(self, *lengths, invalid=False):
        self.run_wire_case([(b"Content-Length", value) for value in lengths],
                           envelope_bytes(), invalid=invalid)

    def test_invalid_content_length(self):
        self.length_case(b"invalid", invalid=True)

    def test_negative_content_length(self):
        self.length_case(b"-1", invalid=True)

    def test_conflicting_content_lengths(self):
        length = len(envelope_bytes())
        self.length_case(str(length).encode(), str(length + 1).encode(), invalid=True)

    def test_duplicate_identical_content_lengths(self):
        length = str(len(envelope_bytes())).encode()
        self.length_case(length, length)
        self.length_case(length + b", " + length)
        self.length_case(b"0" + length, length)

    def test_malformed_content_length_lists(self):
        length = str(len(envelope_bytes())).encode()
        for malformed in (b"+" + length, b"", length + b",", length + b", 0",
                          b"9" * 5000):
            with self.subTest(length=malformed[:30]):
                self.length_case(malformed, invalid=True)

    def test_transfer_encoding_content_length_conflict(self):
        body = envelope_bytes()
        wire = b"%x\r\n" % len(body) + body + b"\r\n0\r\n\r\n"
        self.run_wire_case([(b"Transfer-Encoding", b"chunked"),
                            (b"Content-Length", str(len(body)).encode())],
                           wire, invalid=True)

    def test_unsupported_transfer_encoding(self):
        for encoding in (b"gzip", b"identity", b"gzip, chunked", b"chunked, chunked", b""):
            with self.subTest(encoding=encoding):
                self.run_wire_case([(b"Transfer-Encoding", encoding)],
                                   envelope_bytes(), invalid=True)

    def test_duplicate_transfer_encoding(self):
        body = envelope_bytes()
        wire = b"%x\r\n" % len(body) + body + b"\r\n0\r\n\r\n"
        self.run_wire_case([(b"Transfer-Encoding", b"chunked"),
                            (b"Transfer-Encoding", b"chunked")], wire, invalid=True)

    def test_valid_transfer_encoding_whitespace_and_case(self):
        body = envelope_bytes()
        wire = b"%x\r\n" % len(body) + body + b"\r\n0\r\n\r\n"
        self.run_wire_case([(b"Transfer-Encoding", b"CHUNKED \t")], wire)

    def json_case(self, body, *, invalid=False, expected=None):
        self.run_wire_case([(b"Content-Length", str(len(body)).encode())], body,
                           invalid=invalid, expected=expected)

    def test_duplicate_done_fields(self):
        self.json_case(b'{"response":"text","done":false,"done":true}', invalid=True)

    def test_duplicate_response_fields(self):
        self.json_case(b'{"response":"first","response":"second","done":true}', invalid=True)

    def test_duplicate_nested_metadata_and_escaped_keys(self):
        for body in (b'{"response":"text","done":true,"extra":{"x":1,"x":2}}',
                     b'{"response":"text","done":true,"d\\u006fne":true}',
                     b'{"response":"text","done":true,"extra":[{"x":1,"x":1}]}'):
            with self.subTest(body=body):
                self.json_case(body, invalid=True)

    def test_unique_nested_metadata_preserved(self):
        expected = {"response": "  text\n", "done": True,
                    "extra": {"x": 1, "list": [{"x": 2}]}}
        self.json_case(json.dumps(expected).encode(), expected=expected)


if __name__ == "__main__":
    unittest.main()
