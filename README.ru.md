# alertmanager-ntfy

[![en](https://img.shields.io/badge/lang-en-red.svg)](https://github.com/dzhurinskij/alertmanager-ntfy/blob/main/README.md)
[![ru](https://img.shields.io/badge/lang-ru-green.svg)](https://github.com/dzhurinskij/alertmanager-ntfy/blob/main/README.ru.md)

Единственный скрипт на чистой стандартной библиотеке Python, который принимает
вебхуки [Prometheus Alertmanager](https://prometheus.io/docs/alerting/latest/configuration/#webhook_config)
и пересылает их как уведомления в [ntfy](https://ntfy.sh).

## Как это работает

1. Alertmanager шлёт POST на `http://<host>:<port>/` (или на `/<topic>`).
2. Скрипт собирает из алертов заголовок `[FIRING] AlertName`, тело (description /
   message / summary + метки), приоритет и эмодзи-теги.
3. Уведомление публикуется в ntfy (JSON-публикация, `urllib` — без внешних зависимостей).

- Топик можно задать путём запроса: `POST /my-topic` → уведомление в топик `my-topic`.
- Приоритет: числовая аннотация (или метка) `priority` (1–5), иначе `severity`
  (`critical` → 5, `warning` → 4, `info`/иное → 3).
- Теги: эмодзи по severity (`rotating_light`, `warning`, `information_source`) и статусу (`fire`, `white_check_mark`).
- `click` = `generatorURL` алерта.
- Авторизация: `--ntfy-token` (Bearer) или `--ntfy-user`/`--ntfy-password` (Basic).

## Пример

Уведомление, полученное из вебхука, в Android-приложении ntfy:

<p align="center">
  <img src="docs/images/android.jpeg" alt="Уведомление ntfy на Android" width="300">
</p>

## Запуск

```bash
./alertmanager-ntfy.py --listen 0.0.0.0 --port 8080 --topic alertmanager
```

Флаги перекрывают переменные окружения:

| Флаг | Env | По умолчанию |
|---|---|---|
| `--listen` | `LISTEN_ADDR` | `0.0.0.0` |
| `--port` | `PORT` | `8080` |
| `--ntfy-url` | `NTFY_URL` | `https://ntfy.sh` |
| `--topic` | `NTFY_TOPIC` | `alertmanager` |
| `--ntfy-token` | `NTFY_TOKEN` | — |
| `--ntfy-user` / `--ntfy-password` | `NTFY_USER` / `NTFY_PASSWORD` | — |
| `--debug` | — | выключено |

## Docker

```bash
docker build -t alertmanager-ntfy .
docker run -p 8080:8080 -e NTFY_TOPIC=alertmanager alertmanager-ntfy
```

Пример docker-compose:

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

## Настройка Alertmanager

```yaml
route:
  receiver: ntfy
receivers:
  - name: ntfy
    webhook_configs:
      - url: http://alertmanager-ntfy:8080/alertmanager
        send_resolved: true
```

## Проверка с помощью curl

Health-check — GET на любой путь отвечает `200` и `{"status": "ok"}`:

```bash
curl -sS http://localhost:8080/
# {"status": "ok"}

# только код ответа
curl -sS -o /dev/null -w '%{http_code}\n' http://localhost:8080/
# 200
```

Тестовый алерт (firing) в дефолтный топик — `POST /`:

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

Топик можно переопределить путём запроса (`POST /<topic>`):

```bash
curl -sS -X POST http://localhost:8080/alerts-dev \
  -H 'Content-Type: application/json' \
  -d '{"alerts": [{"status": "firing", "labels": {"alertname": "Test", "severity": "warning"}}]}'
# {"topic": "alerts-dev", "status": "ok"}
```

Resolved-уведомление:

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

Коды ошибок:

```bash
# битый JSON -> 400 {"error": "..."}
curl -sS -o /dev/null -w '%{http_code}\n' -X POST http://localhost:8080/ \
  -H 'Content-Type: application/json' -d 'not-json'
# 400

# нет алертов в payload -> 400 {"error": "no alerts in payload"}
curl -sS -X POST http://localhost:8080/ \
  -H 'Content-Type: application/json' -d '{"alerts": []}'

# ntfy недоступен/ошибся -> 502 {"error": "failed to publish to ntfy"}
```

## Разработка

Тесты (мок-сервер ntfy включён, внешних запросов нет):

```bash
python3 -m unittest discover -s tests -v
```
