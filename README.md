# alertmanager-ntfy

[![en](https://img.shields.io/badge/lang-en-red.svg)](https://github.com/dzhurinskij/alertmanager-ntfy/blob/main/README.md)
[![ru](https://img.shields.io/badge/lang-ru-green.svg)](https://github.com/dzhurinskij/alertmanager-ntfy/blob/main/README.ru.md)

A single script built on the pure Python standard library that accepts
[Prometheus Alertmanager](https://prometheus.io/docs/alerting/latest/configuration/#webhook_config)
webhooks and forwards them as notifications to [ntfy](https://ntfy.sh).

## How it works

1. Alertmanager sends a POST to `http://<host>:<port>/` (or to `/<topic>`).
2. The script builds from the alerts a title of the form `[FIRING] AlertName`,
   a body (description / message / summary + labels), a priority and emoji tags.
3. The notification is published to ntfy (JSON publish via `urllib` — no external dependencies).

- The topic can be set via the request path: `POST /my-topic` → notification to topic `my-topic`.
- Priority: a numeric `priority` annotation (or label) (1–5), otherwise `severity`
  (`critical` → 5, `warning` → 4, `info`/anything else → 3).
- Tags: emoji by severity (`rotating_light`, `warning`, `information_source`) and status (`fire`, `white_check_mark`).
- `click` = the alert's `generatorURL`.
- Authentication: `--ntfy-token` (Bearer) or `--ntfy-user`/`--ntfy-password` (Basic).

## Example

A notification produced by the webhook, as seen in the ntfy Android app:

<p align="center">
  <img src="docs/images/android.jpeg" alt="ntfy notification on Android" width="300">
</p>

## Running

```bash
./alertmanager-ntfy.py --listen 0.0.0.0 --port 8080 --topic alertmanager
```

CLI flags override environment variables:

| Flag | Env | Default |
|---|---|---|
| `--listen` | `LISTEN_ADDR` | `0.0.0.0` |
| `--port` | `PORT` | `8080` |
| `--ntfy-url` | `NTFY_URL` | `https://ntfy.sh` |
| `--topic` | `NTFY_TOPIC` | `alertmanager` |
| `--ntfy-token` | `NTFY_TOKEN` | — |
| `--ntfy-user` / `--ntfy-password` | `NTFY_USER` / `NTFY_PASSWORD` | — |
| `--debug` | — | disabled |

## Docker

```bash
docker build -t alertmanager-ntfy .
docker run -p 8080:8080 -e NTFY_TOPIC=alertmanager alertmanager-ntfy
```

Example docker-compose:

```yaml
services:
  alertmanager-ntfy:
    build: .
    ports:
      - "8080:8080"
    environment:
      NTFY_URL: https://ntfy.sh
      NTFY_TOPIC: alertmanager
      # NTFY_TOKEN: tk_xxx
```

## Alertmanager configuration

```yaml
route:
  receiver: ntfy
receivers:
  - name: ntfy
    webhook_configs:
      - url: http://alertmanager-ntfy:8080/alertmanager
        send_resolved: true
```

## Testing with curl

Health-check — a GET to any path returns `200` and `{"status": "ok"}`:

```bash
curl -sS http://localhost:8080/
# {"status": "ok"}

# response code only
curl -sS -o /dev/null -w '%{http_code}\n' http://localhost:8080/
# 200
```

A test alert (firing) to the default topic — `POST /`:

```bash
curl -sS -X POST http://localhost:8080/ \
  -H 'Content-Type: application/json' \
  -d '{
    "status": "firing",
    "alerts": [
      {
        "status": "firing",
        "labels": {
          "alertname": "InstanceDown",
          "instance": "web-1:9100",
          "job": "node_exporter",
          "severity": "critical"
        },
        "annotations": {
          "description": "web-1:9100 has been down for more than 5 minutes."
        },
        "startsAt": "2024-05-01T10:00:00Z",
        "endsAt": "0001-01-01T00:00:00Z",
        "generatorURL": "http://prometheus:9090/graph?g0.expr=up"
      }
    ]
  }'
# {"topic": "alertmanager", "status": "ok"}
```

The topic can be overridden via the request path (`POST /<topic>`):

```bash
curl -sS -X POST http://localhost:8080/alerts-dev \
  -H 'Content-Type: application/json' \
  -d '{"alerts": [{"status": "firing", "labels": {"alertname": "Test", "severity": "warning"}}]}'
# {"topic": "alerts-dev", "status": "ok"}
```

A resolved notification:

```bash
curl -sS -X POST http://localhost:8080/alertmanager \
  -H 'Content-Type: application/json' \
  -d '{
    "status": "resolved",
    "alerts": [
      {
        "status": "resolved",
        "labels": {
          "alertname": "InstanceDown",
          "instance": "web-1:9100",
          "job": "node_exporter",
          "severity": "critical"
        },
        "annotations": {
          "description": "web-1:9100 is back up."
        },
        "endsAt": "2024-05-01T10:07:00Z"
      }
    ]
  }'
# {"topic": "alertmanager", "status": "ok"}
```

Error codes:

```bash
# broken JSON -> 400 {"error": "..."}
curl -sS -o /dev/null -w '%{http_code}\n' -X POST http://localhost:8080/ \
  -H 'Content-Type: application/json' -d 'not-json'
# 400

# no alerts in the payload -> 400 {"error": "no alerts in payload"}
curl -sS -X POST http://localhost:8080/ \
  -H 'Content-Type: application/json' -d '{"alerts": []}'

# ntfy unavailable or errored -> 502 {"error": "failed to publish to ntfy"}
```

## Development

Tests (a mock ntfy server is used, no external requests):

```bash
python3 -m unittest discover -s tests -v
```
