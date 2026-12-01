import base64
import hashlib
import hmac
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import app as geo_app
import db as geo_db


class GeoLogTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.temp_db.close()
        os.environ["GEO_DB_PATH"] = self.temp_db.name
        os.environ["LOCATION_API_TOKEN"] = "test-secret-token"
        os.environ["LINE_CHANNEL_SECRET"] = "test-line-secret"
        os.environ["LINE_CHANNEL_ACCESS_TOKEN"] = "test-line-access-token"
        os.environ["ALLOWED_LINE_USER_IDS"] = "U1234567890"

        geo_db.init_db(self.temp_db.name)
        geo_app.app.config["TESTING"] = True
        self.client = geo_app.app.test_client()

    def tearDown(self):
        if os.path.exists(self.temp_db.name):
            os.unlink(self.temp_db.name)

    def _sign_line_body(self, body_bytes: bytes) -> str:
        mac = hmac.new(b"test-line-secret", body_bytes, hashlib.sha256).digest()
        return base64.b64encode(mac).decode("utf-8")

    def test_health(self):
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json(), {"status": "ok"})

    def test_location_api_unauthorized(self):
        resp = self.client.post("/api/location", json={"lat": 35.6812, "lon": 139.7671})
        self.assertEqual(resp.status_code, 401)

    def test_location_api_owntracks_and_generic(self):
        # 1. OwnTracks payload with Basic Auth
        basic_creds = base64.b64encode(b"ichi4b:test-secret-token").decode("utf-8")
        owntracks_payload = {
            "_type": "location",
            "lat": 35.681236,
            "lon": 139.767125,
            "acc": 12,
            "batt": 88,
            "tid": "ip",
            "tst": 1763210000,
        }
        resp = self.client.post(
            "/api/location",
            json=owntracks_payload,
            headers={"Authorization": f"Basic {basic_creds}", "X-Limit-D": "my-iphone"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json(), [])

        # 2. Generic JSON payload with Bearer token
        generic_payload = {
            "latitude": 35.689500,
            "longitude": 139.691700,
            "device": "my-iphone",
            "battery": 82,
        }
        resp2 = self.client.post(
            "/api/location",
            json=generic_payload,
            headers={"Authorization": "Bearer test-secret-token"},
        )
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.get_json()["status"], "saved")

        # Verify latest location and history
        latest = geo_db.get_latest_location()
        self.assertIsNotNone(latest)
        self.assertAlmostEqual(latest["latitude"], 35.689500)
        self.assertEqual(latest["battery"], 82)

        history = geo_db.get_location_history(limit=5)
        self.assertEqual(len(history), 2)

    @patch("app.send_line_reply")
    def test_line_webhook_commands(self, mock_reply):
        mock_reply.return_value = (True, "ok")

        # Seed a location
        geo_db.save_location(
            latitude=35.681236,
            longitude=139.767125,
            device_id="iphone",
            accuracy=10.0,
            battery=91,
        )

        # Send "現在地" command via LINE webhook
        webhook_payload = {
            "events": [
                {
                    "type": "message",
                    "replyToken": "reply-token-1",
                    "source": {"type": "user", "userId": "U1234567890"},
                    "message": {"type": "text", "text": "現在地"},
                }
            ]
        }
        body_bytes = json.dumps(webhook_payload).encode("utf-8")
        sig = self._sign_line_body(body_bytes)

        resp = self.client.post(
            "/webhook/line",
            data=body_bytes,
            headers={"Content-Type": "application/json", "X-Line-Signature": sig},
        )
        self.assertEqual(resp.status_code, 200)
        mock_reply.assert_called_once()
        reply_token, messages = mock_reply.call_args[0]
        self.assertEqual(reply_token, "reply-token-1")
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0]["type"], "location")
        self.assertIn("https://www.google.com/maps?q=35.681236,139.767125", messages[1]["text"])


if __name__ == "__main__":
    unittest.main()
