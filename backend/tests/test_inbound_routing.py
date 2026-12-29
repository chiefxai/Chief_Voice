from pathlib import Path
from io import BytesIO
import tempfile
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

from voice_platform.inbound_routing import (
    InboundRoutingConflict, InboundRoutingError, InboundRoutingService, InboundRoutingStore,
    VobizInboundRouting,
)


class FakeInboundRoutingAdapter:
    def __init__(self, current=None):
        self.current = current
        self.created = 0
        self.assigned = []
        self.detached = []
        self.deleted_applications = []
        self.restore_error = None

    def create_application(self, name, answer_url, hangup_url):
        self.created += 1
        assert name == "ChiefVoice inbound"
        assert answer_url.endswith("/answer")
        assert hangup_url.endswith("/hangup")
        return "cv-app-1"

    def current_application_id(self, number):
        return self.current

    def assign_number(self, number, application_id):
        self.assigned.append((number, application_id))
        self.current = application_id

    def detach_number(self, number):
        self.detached.append(number)
        self.current = None

    def restore_number(self, number, application_id):
        if self.restore_error:
            code, self.restore_error = self.restore_error, None
            raise InboundRoutingError(code)
        if application_id:
            self.assign_number(number, application_id)
        else:
            self.detach_number(number)

    def delete_application(self, application_id):
        self.deleted_applications.append(application_id)


class InboundRoutingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = InboundRoutingStore(str(Path(self.temp_dir.name) / "routing.sqlite"))
        self.service = InboundRoutingService(self.store)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_first_assignment_creates_and_reuses_account_application(self):
        adapter = FakeInboundRoutingAdapter()
        for _ in range(2):
            self.service.assign("provider-x", adapter, "acct-a", "num-a", "+14155550100",
                                "https://api.example/vobiz/accounts/acct-a/answer",
                                "https://api.example/vobiz/accounts/acct-a/hangup", False)
        self.assertEqual(adapter.created, 1)
        self.assertEqual(adapter.assigned, [("+14155550100", "cv-app-1")])
        self.assertEqual(self.store.application_id("acct-a"), "cv-app-1")
        self.assertEqual(self.store.number_assignment("acct-a", "num-a")["status"], "active")

    def test_existing_application_is_not_overwritten_without_approval(self):
        adapter = FakeInboundRoutingAdapter("existing-app")
        with self.assertRaises(InboundRoutingConflict) as error:
            self.service.assign("vobiz", adapter, "acct-a", "num-a", "+14155550100",
                                "https://api.example/answer", "https://api.example/hangup", False)
        self.assertEqual(error.exception.application_id, "existing-app")
        self.assertEqual(adapter.created, 0)
        self.assertEqual(adapter.assigned, [])

    def test_approved_assignment_restores_previous_application_on_release(self):
        adapter = FakeInboundRoutingAdapter("old-app")
        self.service.assign("vobiz", adapter, "acct-a", "num-a", "+14155550100",
                            "https://api.example/answer", "https://api.example/hangup", True)
        self.service.release("vobiz", adapter, "acct-a", "num-a", "+14155550100")
        self.assertEqual(adapter.current, "old-app")
        self.assertEqual(adapter.assigned, [("+14155550100", "cv-app-1"), ("+14155550100", "old-app")])
        self.assertEqual(adapter.deleted_applications, ["cv-app-1"])
        self.assertIsNone(self.store.number_assignment("acct-a", "num-a"))

    def test_assignment_without_previous_application_detaches_on_release(self):
        adapter = FakeInboundRoutingAdapter()
        self.service.assign("vobiz", adapter, "acct-a", "num-a", "+14155550100",
                            "https://api.example/answer", "https://api.example/hangup", False)
        self.service.release("vobiz", adapter, "acct-a", "num-a", "+14155550100")
        self.assertIsNone(adapter.current)
        self.assertEqual(adapter.detached, ["+14155550100"])

    def test_release_detaches_managed_app_when_number_record_is_missing(self):
        adapter = FakeInboundRoutingAdapter("cv-app-1")
        self.store.save_application_id("acct-a", "cv-app-1")

        self.service.release("vobiz", adapter, "acct-a", "num-a", "+14155550100")

        self.assertIsNone(adapter.current)
        self.assertEqual(adapter.detached, ["+14155550100"])
        self.assertEqual(adapter.deleted_applications, ["cv-app-1"])
        self.assertIsNone(self.store.application_id("acct-a"))

    def test_release_preserves_number_rerouted_outside_chiefvoice(self):
        adapter = FakeInboundRoutingAdapter()
        self.service.assign("vobiz", adapter, "acct-a", "num-a", "+14155550100",
                            "https://api.example/answer", "https://api.example/hangup", False)
        adapter.current = "external-app"

        self.service.release("vobiz", adapter, "acct-a", "num-a", "+14155550100")

        self.assertEqual(adapter.current, "external-app")
        self.assertEqual(adapter.detached, [])
        self.assertIsNone(self.store.number_assignment("acct-a", "num-a"))
        self.assertEqual(adapter.deleted_applications, ["cv-app-1"])

    def test_release_detaches_when_previous_application_was_deleted(self):
        adapter = FakeInboundRoutingAdapter("old-app")
        self.service.assign("vobiz", adapter, "acct-a", "num-a", "+14155550100",
                            "https://api.example/answer", "https://api.example/hangup", True)
        adapter.restore_error = "vobiz_number_or_application_not_found"

        self.service.release("vobiz", adapter, "acct-a", "num-a", "+14155550100")

        self.assertIsNone(adapter.current)
        self.assertEqual(adapter.detached, ["+14155550100"])
        self.assertIsNone(self.store.number_assignment("acct-a", "num-a"))

    def test_release_detaches_when_vobiz_rejects_stale_previous_application(self):
        adapter = FakeInboundRoutingAdapter("old-app")
        self.service.assign("vobiz", adapter, "acct-a", "num-a", "+14155550100",
                            "https://api.example/answer", "https://api.example/hangup", True)
        adapter.restore_error = "vobiz_http_400"

        self.service.release("vobiz", adapter, "acct-a", "num-a", "+14155550100")

        self.assertIsNone(adapter.current)
        self.assertEqual(adapter.detached, ["+14155550100"])
        self.assertIsNone(self.store.number_assignment("acct-a", "num-a"))

    def test_vobiz_detach_uses_documented_delete_operation(self):
        captured = {}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _limit):
                return b'{"ok":true}'

        class Opener:
            def open(self, request, timeout):
                captured["method"] = request.get_method()
                captured["url"] = request.full_url
                captured["body"] = request.data
                captured["timeout"] = timeout
                return Response()

        adapter = VobizInboundRouting("auth-id", "auth-token")
        with patch("voice_platform.inbound_routing.build_opener", return_value=Opener()):
            adapter.detach_number("+14155550100")

        self.assertEqual(captured["method"], "DELETE")
        self.assertTrue(captured["url"].endswith("/numbers/%2B14155550100/application"))
        self.assertIsNone(captured["body"])

    def test_vobiz_http_error_logs_safe_operation_label(self):
        class Opener:
            def open(self, request, timeout):
                raise HTTPError(request.full_url, 400, "Bad Request", {}, BytesIO(b"details"))

        adapter = VobizInboundRouting("auth-id", "auth-token")
        with patch("voice_platform.inbound_routing.build_opener", return_value=Opener()):
            with self.assertLogs("voice.bridge", level="WARNING") as captured:
                with self.assertRaises(InboundRoutingError) as error:
                    adapter.detach_number("+14155550100")

        self.assertEqual(error.exception.code, "vobiz_http_400")
        self.assertIn("operation=detach_application", captured.output[0])
        self.assertNotIn("+14155550100", captured.output[0])


if __name__ == "__main__":
    unittest.main()
