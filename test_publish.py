import json
import os
import tempfile
import unittest

import db as geo_db
import publish_github as pub


class PublishGithubTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_geo.db")
        self.out_path = os.path.join(self.tmpdir.name, "data.enc.json")
        self.state_path = os.path.join(self.tmpdir.name, "state.json")
        geo_db.init_db(self.db_path)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_encrypt_and_decrypt_roundtrip(self):
        geo_db.save_location(
            latitude=35.681236,
            longitude=139.767125,
            device_id="iphone",
            accuracy=10.5,
            altitude=12.0,
            battery=88,
            source="owntracks",
            db_path=self.db_path,
        )
        geo_db.save_location(
            latitude=35.689500,
            longitude=139.691700,
            device_id="iphone",
            accuracy=8.0,
            battery=82,
            source="api",
            db_path=self.db_path,
        )

        token = "super-secret-view-token-123"
        res = pub.write_encrypted_file(
            passphrase=token,
            output_path=self.out_path,
            db_path=self.db_path,
            state_path=self.state_path,
        )
        self.assertFalse(res["skipped"])
        self.assertTrue(os.path.exists(self.out_path))

        with open(self.out_path, "r", encoding="utf-8") as f:
            raw_text = f.read()
            envelope = json.loads(raw_text)

        # Plaintext coordinates must not appear in the encrypted JSON file
        self.assertNotIn("35.681236", raw_text)
        self.assertNotIn("139.767125", raw_text)
        self.assertNotIn("iphone", raw_text)
        self.assertEqual(envelope["cipher"], "AES-256-GCM")
        self.assertEqual(envelope["kdf"], "PBKDF2-HMAC-SHA256")

        # Decryption succeeds with the right token
        decrypted = pub.decrypt_payload(envelope, token)
        self.assertEqual(decrypted["stats"]["total_records"], 2)
        self.assertEqual(len(decrypted["locations"]), 2)
        self.assertAlmostEqual(decrypted["locations"][0]["latitude"], 35.689500)

        # Decryption fails with a wrong token
        with self.assertRaises(Exception):
            pub.decrypt_payload(envelope, "wrong-token")

    def test_skip_if_unchanged(self):
        token = "secret-token-xyz"
        res1 = pub.write_encrypted_file(
            passphrase=token,
            output_path=self.out_path,
            db_path=self.db_path,
            skip_if_unchanged=True,
            state_path=self.state_path,
        )
        self.assertFalse(res1["skipped"])

        res2 = pub.write_encrypted_file(
            passphrase=token,
            output_path=self.out_path,
            db_path=self.db_path,
            skip_if_unchanged=True,
            state_path=self.state_path,
        )
        self.assertTrue(res2["skipped"])

        # Add a new record -> should publish again
        geo_db.save_location(
            latitude=35.658581,
            longitude=139.745433,
            device_id="iphone",
            db_path=self.db_path,
        )
        res3 = pub.write_encrypted_file(
            passphrase=token,
            output_path=self.out_path,
            db_path=self.db_path,
            skip_if_unchanged=True,
            state_path=self.state_path,
        )
        self.assertFalse(res3["skipped"])


if __name__ == "__main__":
    unittest.main()
