import json
import os
import tempfile
import unittest

from flask import Flask
from sovereign_forge import create_keyforge_blueprint


class KeyForgeApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test.sqlite3")
        self.previous = {
            name: os.environ.get(name)
            for name in ("SOVEREIGN_KEY_PEPPER", "SOVEREIGN_MASTER_SECRET")
        }
        os.environ["SOVEREIGN_KEY_PEPPER"] = "test-pepper-with-enough-randomness"
        os.environ["SOVEREIGN_MASTER_SECRET"] = "test-master-secret"
        app = Flask(__name__)
        app.register_blueprint(create_keyforge_blueprint(self.db_path))
        self.client = app.test_client()
        self.headers = {"X-Sovereign-Master-Key": "test-master-secret"}

    def tearDown(self):
        for name, value in self.previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.temp_dir.cleanup()

    def test_create_verify_quota_and_revoke(self):
        response = self.client.post(
            "/v1/keys",
            headers=self.headers,
            json={"label": "test-client", "scopes": ["chat:read"], "max_requests": 1},
        )
        self.assertEqual(response.status_code, 201)
        created = response.get_json()
        self.assertTrue(created["key"].startswith("sk_sov_live_"))

        verified = self.client.post("/v1/keys/verify", json={"key": created["key"]})
        self.assertEqual(verified.status_code, 200)
        self.assertEqual(verified.get_json()["scopes"], ["chat:read"])

        exhausted = self.client.post("/v1/keys/verify", json={"key": created["key"]})
        self.assertEqual(exhausted.status_code, 429)

        revoked = self.client.post(
            f"/v1/keys/{created['id']}/revoke", headers=self.headers
        )
        self.assertEqual(revoked.status_code, 200)
        invalid = self.client.post("/v1/keys/verify", json={"key": created["key"]})
        self.assertEqual(invalid.status_code, 401)

    def test_admin_routes_require_secret(self):
        response = self.client.get("/v1/keys")
        self.assertEqual(response.status_code, 401)

    def test_invalid_key_payload_is_rejected(self):
        response = self.client.post("/v1/keys", headers=self.headers, json=[])
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
