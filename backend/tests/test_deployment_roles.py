import unittest

from voice_platform.app import DeploymentRoleMiddleware


class DeploymentRoleMiddlewareTests(unittest.IsolatedAsyncioTestCase):
    async def invoke(self, path: str) -> int:
        async def downstream(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        middleware = DeploymentRoleMiddleware(downstream)
        middleware.role = "programmatic"
        messages = []

        async def send(message):
            messages.append(message)

        await middleware(
            {"type": "http", "path": path},
            lambda: None,
            send,
        )
        return next(message["status"] for message in messages if message["type"] == "http.response.start")

    async def test_programmatic_service_accepts_account_scoped_inbound_callbacks(self):
        for path in (
            "/vobiz/accounts/acct-a/answer",
            "/vobiz/accounts/acct-a/hangup",
            "/vobiz/accounts/acct-a/recording-ready",
        ):
            with self.subTest(path=path):
                self.assertEqual(await self.invoke(path), 200)

    async def test_programmatic_service_accepts_legacy_inbound_callbacks(self):
        for path in ("/vobiz/answer", "/vobiz/hangup", "/vobiz/recording-ready"):
            with self.subTest(path=path):
                self.assertEqual(await self.invoke(path), 200)

    async def test_programmatic_service_keeps_other_vobiz_routes_closed(self):
        self.assertEqual(await self.invoke("/vobiz/unrelated"), 404)


if __name__ == "__main__":
    unittest.main()
