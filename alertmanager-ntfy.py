#!/usr/bin/env python3
"""alertmanager-ntfy — forward Prometheus Alertmanager webhook payloads to ntfy.

Receives webhook requests from Prometheus Alertmanager and publishes one ntfy
notification per webhook payload. Only the Python standard library is used.

Webhook payload format (Alertmanager >= 0.16):
    https://prometheus.io/docs/alerting/latest/configuration/#webhook_config

ntfy JSON publish format:
    https://docs.ntfy.sh/publish/#publish-as-json
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import re
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

__version__ = "1.0.0"

log = logging.getLogger("alertmanager-ntfy")

# ntfy topics: alphanumerics, underscore and dash, up to 64 chars.
TOPIC_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# Alertmanager severity label -> ntfy priority (1 min .. 5 urgent).
PRIORITY_MAP = {
    "critical": 5,
    "warning": 4,
    "info": 3,
}
DEFAULT_PRIORITY = 3

# Emoji short codes used as ntfy tags.
SEVERITY_TAGS = {
    "critical": ["rotating_light"],
    "warning": ["warning"],
    "info": ["information_source"],
}
STATUS_TAGS = {
    "firing": ["fire"],
    "resolved": ["white_check_mark"],
}
# Annotations worth putting into the message body, in order of preference.
BODY_ANNOTATIONS = ("description", "message", "summary")
# Labels repeated per alert in the message body.
BODY_LABELS = ("instance", "job", "severity")

DEFAULT_PORT = 8080
DEFAULT_NTFY_URL = "https://ntfy.sh"
DEFAULT_TOPIC = "alertmanager"





class Alert:
    """One alert entry from an Alertmanager webhook payload."""

    __slots__ = (
        "status",
        "labels",
        "annotations",
        "starts_at",
        "ends_at",
        "generator_url",
        "fingerprint",
    )

    def __init__(self, raw: dict) -> None:
        self.status: str = raw.get("status") or "firing"
        labels = raw.get("labels")
        self.labels: dict = labels if isinstance(labels, dict) else {}
        annotations = raw.get("annotations")
        self.annotations: dict = annotations if isinstance(annotations, dict) else {}
        self.starts_at: str = raw.get("startsAt") or ""
        self.ends_at: str = raw.get("endsAt") or ""
        self.generator_url: str = raw.get("generatorURL") or ""
        self.fingerprint: str = raw.get("fingerprint") or ""


class AlertPayload:
    """Parsed Alertmanager webhook POST body."""

    __slots__ = ("status", "alerts")

    def __init__(self, raw: dict) -> None:
        if not isinstance(raw, dict):
            raise ValueError("payload must be a JSON object")
        self.status: str = raw.get("status") or "firing"
        alerts = raw.get("alerts") or []
        if not isinstance(alerts, list):
            raise ValueError("'alerts' must be a list")
        self.alerts: list[Alert] = [Alert(a) for a in alerts if isinstance(a, dict)]


def map_priority(alert: Alert) -> int:
    """Map the alert priority/severity to an ntfy priority (1..5).

    An explicit numeric ``priority`` annotation (or label) wins, otherwise
    the ``severity`` label is mapped, otherwise DEFAULT_PRIORITY is used.
    """
    for source in (alert.annotations, alert.labels):
        try:
            value = int(str(source.get("priority", "")).strip())
        except (TypeError, ValueError):
            continue
        if 1 <= value <= 5:
            return value
    severity = str(alert.labels.get("severity", "")).strip().lower()
    return PRIORITY_MAP.get(severity, DEFAULT_PRIORITY)


def map_tags(alert: Alert) -> list[str]:
    """Emoji tags derived from severity and status."""
    severity = str(alert.labels.get("severity", "")).strip().lower()
    tags = list(SEVERITY_TAGS.get(severity, []))
    tags.extend(STATUS_TAGS.get(alert.status, []))
    # Deduplicate, keep order.
    seen: set[str] = set()
    return [t for t in tags if not (t in seen or seen.add(t))]


def format_alert_line(alert: Alert) -> str:
    """One 'name (label=value, ...)' line for the message body."""
    name = str(alert.labels.get("alertname") or alert.fingerprint or "unknown")
    extras = [
        f"{k}={v}"
        for k, v in alert.labels.items()
        if k != "alertname" and k in BODY_LABELS
    ]
    extras.extend(
        f"{k}={v}" for k, v in alert.labels.items() if k not in BODY_LABELS and k != "alertname"
    )
    return f"{name} ({', '.join(extras)})" if extras else name


def build_message(alert: Alert) -> str:
    """Build the ntfy message body for a single alert."""
    parts: list[str] = []

    annotation = next(
        (alert.annotations[a] for a in BODY_ANNOTATIONS if alert.annotations.get(a)),
        None,
    )
    if annotation:
        parts.append(str(annotation))

    parts.append(format_alert_line(alert))

    if alert.status == "resolved" and alert.ends_at:
        parts.append(f"ended: {alert.ends_at}")
    elif alert.starts_at:
        parts.append(f"started: {alert.starts_at}")

    return "\n".join(parts)


def build_notification(payload: AlertPayload) -> dict:
    """Build the ntfy JSON body for an Alertmanager payload."""
    priority = max(map_priority(a) for a in payload.alerts)
    name = str(payload.alerts[0].labels.get("alertname", "unknown"))
    if len(payload.alerts) > 1:
        name += f" (+{len(payload.alerts) - 1} more)"

    click = next(
        (a.generator_url for a in payload.alerts if a.generator_url),
        "",
    )
    notification = {
        "topic": DEFAULT_TOPIC,
        "title": f"[{payload.status.upper()}] {name}",
        "message": build_message(payload.alerts[0]),
        "priority": priority,
        "tags": map_tags(payload.alerts[0]),
    }
    if click:
        notification["click"] = click
    return notification


def publish_to_ntfy(notification: dict, ntfy_url: str, auth_header: str | None = None) -> None:
    """POST a notification dict to the ntfy JSON publish endpoint."""
    data = json.dumps(notification).encode("utf-8")
    req = urllib.request.Request(
        ntfy_url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": f"alertmanager-ntfy/{__version__}",
        },
    )
    if auth_header:
        req.add_header("Authorization", auth_header)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
        log.error("ntfy returned HTTP %s: %s", exc.code, detail)
        raise NtfyError(f"ntfy HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        log.error("cannot reach ntfy at %s: %s", ntfy_url, exc.reason)
        raise NtfyError(f"cannot reach ntfy: {exc.reason}") from exc
    log.info("published to %s: %s", ntfy_url, body.strip()[:100])


class NtfyError(RuntimeError):
    """Raised when publishing to ntfy fails."""


def build_auth_header(username: str = "", password: str = "", token: str = "") -> str | None:
    """Build the ntfy Authorization header value, or None when unauthenticated."""
    if token:
        return f"Bearer {token}"
    if username:
        creds = f"{username}:{password}".encode("utf-8")
        return "Basic " + base64.b64encode(creds).decode("ascii")
    return None


def resolve_topic(path: str, default: str = DEFAULT_TOPIC) -> str:
    """Extract a safe ntfy topic from the request path."""
    topic = path.strip("/").split("/")[0] if path else ""
    return topic if TOPIC_RE.fullmatch(topic) else default



class WebhookHandler(BaseHTTPRequestHandler):
    """Handle Alertmanager webhook POSTs and forward them to ntfy."""

    # Set per-deployment in serve(); class attributes so tests can override them.
    ntfy_url: str = DEFAULT_NTFY_URL
    auth_header: str | None = None
    default_topic: str = DEFAULT_TOPIC

    server_version = f"alertmanager-ntfy/{__version__}"
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802
        """Health check endpoint."""
        self._respond(200, {"status": "ok"})

    def do_POST(self) -> None:  # noqa: N802
        """Accept an Alertmanager webhook payload and publish to ntfy."""
        try:
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length) if length > 0 else b""
            payload = AlertPayload(json.loads(body.decode("utf-8") or "{}"))
        except (ValueError, json.JSONDecodeError) as exc:
            log.warning("bad request on %s: %s", self.path, exc)
            self._respond(400, {"error": str(exc)})
            return

        if not payload.alerts:
            self._respond(400, {"error": "no alerts in payload"})
            return

        notification = build_notification(payload)
        notification["topic"] = resolve_topic(self.path, self.default_topic)

        try:
            publish_to_ntfy(notification, self.ntfy_url, self.auth_header)
        except NtfyError:
            self._respond(502, {"error": "failed to publish to ntfy"})
            return
        self._respond(200, {"topic": notification["topic"], "status": "ok"})

    def log_message(self, fmt: str, *args) -> None:  # noqa: A002
        """Route default access logs through our logger."""
        log.info("%s - %s", self.address_string(), fmt % args)

    def _respond(self, code: int, obj: dict) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve(args: argparse.Namespace) -> None:
    """Run the webhook server until interrupted."""
    WebhookHandler.ntfy_url = args.ntfy_url.rstrip("/")
    WebhookHandler.auth_header = build_auth_header(
        args.ntfy_user, args.ntfy_password, args.ntfy_token
    )
    WebhookHandler.default_topic = args.topic

    server = ThreadingHTTPServer((args.listen, args.port), WebhookHandler)
    log.info(
        "listening on %s:%s, forwarding to %s (topic '%s')",
        args.listen, args.port, WebhookHandler.ntfy_url, WebhookHandler.default_topic,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("shutting down")
    finally:
        server.server_close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command line arguments (CLI flags override env variables)."""
    parser = argparse.ArgumentParser(
        prog="alertmanager-ntfy",
        description="Forward Prometheus Alertmanager webhook payloads to ntfy.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--listen", default=os.environ.get("LISTEN_ADDR", "0.0.0.0"),
        help="address to bind (default: 0.0.0.0, env: LISTEN_ADDR)",
    )
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("PORT", str(DEFAULT_PORT))),
        help="port to bind (default: 8080, env: PORT)",
    )
    parser.add_argument(
        "--ntfy-url", default=os.environ.get("NTFY_URL", DEFAULT_NTFY_URL),
        help="ntfy server root URL (default: https://ntfy.sh, env: NTFY_URL)",
    )
    parser.add_argument(
        "--topic", default=os.environ.get("NTFY_TOPIC", DEFAULT_TOPIC),
        help="default ntfy topic (default: alertmanager, env: NTFY_TOPIC)",
    )
    parser.add_argument(
        "--ntfy-token", default=os.environ.get("NTFY_TOKEN", ""),
        help="ntfy access token for Bearer auth (env: NTFY_TOKEN)",
    )
    parser.add_argument(
        "--ntfy-user", default=os.environ.get("NTFY_USER", ""),
        help="ntfy username for Basic auth (env: NTFY_USER)",
    )
    parser.add_argument(
        "--ntfy-password", default=os.environ.get("NTFY_PASSWORD", ""),
        help="ntfy password for Basic auth (env: NTFY_PASSWORD)",
    )
    parser.add_argument("--debug", action="store_true", help="enable debug logging")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Entry point."""
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    serve(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())