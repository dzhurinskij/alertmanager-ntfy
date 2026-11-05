"""Tests for alertmanager-ntfy."""

import base64
import importlib.util
import json
import logging
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MODULE_PATH = REPO_ROOT / "alertmanager-ntfy.py"

_spec = importlib.util.spec_from_file_location("alertmanager_ntfy", MODULE_PATH)
am = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(am)


def alertmanager_payload(**overrides):
    """A realistic Alertmanager webhook body."""
    alert = {
        "status": "firing",
        "labels": {
            "alertname": "HighCPU",
            "instance": "web-1:9100",
            "job": "node",
            "severity": "critical",
        },
        "annotations": {
            "description": "CPU usage above 90% for 10 minutes",
            "summary": "High CPU on web-1",
        },
        "startsAt": "2026-01-01T00:00:00Z",
        "endsAt": "0001-01-01T00:00:00Z",
        "generatorURL": "http://prometheus/graph",
    }
    alert.update(overrides)
    return {"version": "4", "groupKey": "g1", "status": "firing", "alerts": [alert]}


class AlertTests(unittest.TestCase):
    def test_parse_minimal_alert(self):
        alert = am.Alert({"labels": {"alertname": "X"}})
        self.assertEqual(alert.labels, {"alertname": "X"})
        self.assertEqual(alert.annotations, {})
        self.assertEqual(alert.status, "firing")
        self.assertEqual(alert.starts_at, "")
        self.assertEqual(alert.ends_at, "")
        self.assertEqual(alert.generator_url, "")

    def test_annotations_beat_labels_for_priority(self):
        alert = am.Alert({"annotations": {"priority": "5"}})
        self.assertEqual(am.map_priority(alert), 5)

    def test_fingerprint_fallback_for_name(self):
        alert = am.Alert({"labels": {"instance": "h:9100"}, "fingerprint": "abc123"})
        line = am.format_alert_line(alert)
        self.assertIn("abc123", line)

    def test_invalid_payload_type_rejected(self):
        with self.assertRaises(ValueError):
            am.AlertPayload([])

    def test_alerts_must_be_list(self):
        with self.assertRaises(ValueError):
            am.AlertPayload({"alerts": "nope"})


class MappingTests(unittest.TestCase):
    def test_priority_by_severity(self):
        cases = {"critical": 5, "warning": 4, "info": 3, "unknown": 3}
        for severity, expected in cases.items():
            alert = am.Alert({"labels": {"severity": severity}})
            self.assertEqual(am.map_priority(alert), expected, severity)

    def test_tags_include_status(self):
        firing = am.Alert({"labels": {"severity": "critical"}, "status": "firing"})
        resolved = am.Alert({"labels": {"severity": "critical"}, "status": "resolved"})
        self.assertIn("rotating_light", am.map_tags(firing))
        self.assertIn("white_check_mark", am.map_tags(resolved))

    def test_tags_are_deduplicated(self):
        alert = am.Alert({"labels": {"severity": "critical"}, "status": "firing"})
        tags = am.map_tags(alert)
        self.assertEqual(len(tags), len(set(tags)))

    def test_message_prefers_description(self):
        alert = am.Alert({
            "labels": {"alertname": "HighCPU"},
            "annotations": {"summary": "s", "description": "d", "message": "m"},
        })
        self.assertEqual(am.build_message(alert).splitlines()[0], "d")

    def test_notification_multiple_alerts(self):
        payload = am.AlertPayload(alertmanager_payload())
        payload.alerts.append(am.Alert({"labels": {"alertname": "Second", "severity": "info"}}))
        note = am.build_notification(payload)
        self.assertEqual(note["priority"], 5)
        self.assertIn("(+1 more)", note["title"])
        self.assertEqual(note["click"], "http://prometheus/graph")


class AuthAndTopicTests(unittest.TestCase):
    def test_token_header(self):
        self.assertEqual(am.build_auth_header(token="tk"), "Bearer tk")

    def test_basic_header(self):
        header = am.build_auth_header("user", "pass")
        self.assertTrue(header.startswith("Basic "))
        self.assertEqual(
            base64.b64decode(header.split(" ", 1)[1]).decode(), "user:pass"
        )

    def test_no_auth(self):
        self.assertIsNone(am.build_auth_header())

    def test_resolve_topic_from_path(self):
        self.assertEqual(am.resolve_topic("/mytopic"), "mytopic")

    def test_resolve_topic_invalid_falls_back(self):
        self.assertEqual(am.resolve_topic("/bad topic!", "fallback"), "fallback")

    def test_resolve_topic_empty_falls_back(self):
        self.assertEqual(am.resolve_topic("/", "fallback"), "fallback")
        self.assertEqual(am.resolve_topic("", "fallback"), "fallback")


class MockNtfyHandler(BaseHTTPRequestHandler):
    """Record POST requests and reply like ntfy.sh would."""

    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        self.server.requests.append(
            {
                "path": self.path,
                "authorization": self.headers.get("Authorization"),
                "content_type": self.headers.get("Content-Type"),
                "body": json.loads(body.decode("utf-8")),
            }
        )
        if self.path in ("/fail", "/fail/"):
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        payload = json.dumps({"id": "test-id"}).encode()
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt: str, *args) -> None:
        pass


class WebhookEndToEndTests(unittest.TestCase):
    """Run the real WebhookHandler against a mock ntfy server."""

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.ntfy = ThreadingHTTPServer(("127.0.0.1", 0), MockNtfyHandler)
        self.ntfy.requests = []
        self.ntfy_thread = threading.Thread(target=self.ntfy.serve_forever, daemon=True)
        self.ntfy_thread.start()

        self.webhook = ThreadingHTTPServer(("127.0.0.1", 0), am.WebhookHandler)
        self.webhook_thread = threading.Thread(target=self.webhook.serve_forever, daemon=True)
        self.webhook_thread.start()
        self.base = f"http://127.0.0.1:{self.webhook.server_address[1]}"

    def tearDown(self):
        logging.disable(logging.NOTSET)
        self.webhook.shutdown()
        self.webhook.server_close()
        self.ntfy.shutdown()
        self.ntfy.server_close()

    def post(self, path: str, body: bytes | str | dict, headers: dict | None = None):
        if isinstance(body, bytes):
            data = body
        elif isinstance(body, str):
            data = body.encode()
        else:
            data = json.dumps(body).encode()
        req = urllib.request.Request(
            self.base + path,
            data=data,
            method="POST",
            headers=headers or {"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def test_valid_alert_is_forwarded(self):
        am.WebhookHandler.ntfy_url = f"http://127.0.0.1:{self.ntfy.server_address[1]}"
        am.WebhookHandler.auth_header = None
        am.WebhookHandler.default_topic = "default-topic"

        status, data = self.post("/", alertmanager_payload())
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["topic"], "default-topic")

        self.assertEqual(len(self.ntfy.requests), 1)
        sent = self.ntfy.requests[0]
        self.assertEqual(sent["path"], "/")
        self.assertEqual(sent["authorization"], None)
        self.assertEqual(sent["body"]["topic"], "default-topic")
        self.assertEqual(sent["body"]["priority"], 5)
        self.assertEqual(sent["body"]["title"], "[FIRING] HighCPU")
        self.assertIn("CPU usage above 90%", sent["body"]["message"])
        self.assertIn("HighCPU", sent["body"]["message"])

    def test_topic_from_path_overrides_default(self):
        am.WebhookHandler.ntfy_url = f"http://127.0.0.1:{self.ntfy.server_address[1]}"
        am.WebhookHandler.auth_header = None
        am.WebhookHandler.default_topic = "default-topic"

        status, data = self.post("/custom-topic", alertmanager_payload())
        self.assertEqual(status, 200)
        self.assertEqual(data["topic"], "custom-topic")
        self.assertEqual(self.ntfy.requests[-1]["body"]["topic"], "custom-topic")

    def test_auth_header_forwarded(self):
        am.WebhookHandler.ntfy_url = f"http://127.0.0.1:{self.ntfy.server_address[1]}"
        am.WebhookHandler.auth_header = "Bearer test-token"
        am.WebhookHandler.default_topic = "t"

        self.post("/", alertmanager_payload())
        self.assertEqual(self.ntfy.requests[-1]["authorization"], "Bearer test-token")

    def test_invalid_json_returns_400(self):
        status, data = self.post("/", "{not json")
        self.assertEqual(status, 400)
        self.assertIn("error", data)
        self.assertEqual(self.ntfy.requests, [])

    def test_empty_alerts_returns_400(self):
        status, _ = self.post("/", {"alerts": []})
        self.assertEqual(status, 400)
        self.assertEqual(self.ntfy.requests, [])

    def test_ntfy_failure_returns_502(self):
        am.WebhookHandler.ntfy_url = f"http://127.0.0.1:{self.ntfy.server_address[1]}/fail"
        am.WebhookHandler.auth_header = None
        am.WebhookHandler.default_topic = "t"

        status, data = self.post("/", alertmanager_payload())
        self.assertEqual(status, 502)
        self.assertIn("error", data)

    def test_health_check(self):
        with urllib.request.urlopen(self.base + "/", timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(resp.read().decode())["status"], "ok")


if __name__ == "__main__":
    unittest.main()
