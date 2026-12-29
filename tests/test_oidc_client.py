import base64
import json
import unittest

from oidc_client import DesktopOIDCError, _b64url, _decode_id_token_nonce


class DesktopOIDCTests(unittest.TestCase):
    def test_base64url_encoding_omits_padding(self):
        encoded = _b64url(b"rr-ops")
        self.assertNotIn("=", encoded)
        self.assertEqual(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)), b"rr-ops")

    def test_nonce_is_read_from_id_token_payload(self):
        payload = _b64url(json.dumps({"nonce": "nonce-value"}).encode("utf-8"))
        self.assertEqual(_decode_id_token_nonce("header." + payload + ".signature"), "nonce-value")

    def test_malformed_id_token_is_rejected(self):
        with self.assertRaises(DesktopOIDCError):
            _decode_id_token_nonce("not-a-jwt")


if __name__ == "__main__":
    unittest.main()
