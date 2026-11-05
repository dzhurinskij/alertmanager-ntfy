FROM python:3.13-alpine

COPY alertmanager-ntfy.py /app/alertmanager-ntfy.py

WORKDIR /app

EXPOSE 8080

ENTRYPOINT ["python3", "alertmanager-ntfy.py"]
