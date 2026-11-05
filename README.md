# alertmanager-ntfy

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

## Разработка

Тесты (мок-сервер ntfy включён, внешних запросов нет):

```bash
python3 -m unittest discover -s tests -v
```
