"""Tests for the optional control API token."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "golmar-local-cloud" / "emulator"))
from control_auth import authorized, request_path, request_token


def req(target="/open", *headers):
    return ("GET " + target + " HTTP/1.1\r\nHost: x\r\n" + "".join(h + "\r\n" for h in headers) + "\r\n").encode()


class ControlAuthTests(unittest.TestCase):
    def test_no_token_configured_allows_everything(self):
        self.assertTrue(authorized(req(), ""))
        self.assertTrue(authorized(req(), None))

    def test_bearer_header(self):
        self.assertTrue(authorized(req("/open", "Authorization: Bearer s3cret"), "s3cret"))
        self.assertTrue(authorized(req("/open", "authorization: bearer s3cret"), "s3cret"))

    def test_custom_header(self):
        self.assertTrue(authorized(req("/status", "X-Golmar-Token: s3cret"), "s3cret"))

    def test_query_parameter_for_stream_urls(self):
        self.assertTrue(authorized(req("/stream.ts?token=s3cret"), "s3cret"))
        self.assertEqual(request_token(req("/stream.ts?a=1&token=t%2Fz")), "t/z")

    def test_missing_or_wrong_token_is_refused(self):
        self.assertFalse(authorized(req("/open"), "s3cret"))
        self.assertFalse(authorized(req("/open", "Authorization: Bearer nope"), "s3cret"))
        self.assertFalse(authorized(req("/open?token="), "s3cret"))
        self.assertFalse(authorized(b"", "s3cret"))

    def test_path_ignores_query_so_tokens_cannot_spoof_routes(self):
        self.assertEqual(request_path(req("/status?token=x/open")), "/status")
        self.assertEqual(request_path(b""), "")


if __name__ == "__main__":
    unittest.main()
