"""Regression checks for the telephony callback backend split."""

import re
import unittest
from pathlib import Path


TEMPLATE = Path(__file__).resolve().parents[2] / "infra" / "api-gateway.yaml.tftpl"


class ApiGatewayRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = TEMPLATE.read_text(encoding="utf-8")

    def backend_for(self, path: str) -> str:
        match = re.search(
            rf"(?m)^  {re.escape(path)}:\n(?P<body>.*?)(?=^  /|\Z)",
            self.source,
            re.DOTALL,
        )
        self.assertIsNotNone(match, f"Gateway path missing: {path}")
        backend = re.search(r'address: "\$\{([^}]+)\}"', match.group("body"))
        self.assertIsNotNone(backend, f"Gateway backend missing: {path}")
        return backend.group(1)

    def test_inbound_vobiz_callbacks_route_to_media(self):
        for path in (
            "/vobiz/accounts/{account_ref}/answer",
            "/vobiz/accounts/{account_ref}/hangup",
            "/vobiz/accounts/{account_ref}/recording-ready",
            "/vobiz/answer",
            "/vobiz/hangup",
            "/vobiz/recording-ready",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.backend_for(path), "media_backend_url")

    def test_programmatic_outbound_callbacks_remain_on_function(self):
        for path in (
            "/programmatic/customers/{customer_id}/outbound",
            "/programmatic/customers/{customer_id}/outbound/{batch_id}",
            "/programmatic-callbacks/vobiz/outbound/{job_id}/{event}",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.backend_for(path), "programmatic_backend_url")

    def test_rest_routes_keep_api_backend(self):
        self.assertIn('address: "${backend_url}"', self.source.split("paths:", 1)[0])


if __name__ == "__main__":
    unittest.main()
