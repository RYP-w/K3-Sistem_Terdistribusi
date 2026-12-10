FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./

CMD ["sh", "-c", "exec gunicorn --bind \"0.0.0.0:${GATEWAY_PORT:-8000}\" --workers 1 --worker-class gthread --threads 8 --keep-alive 30 gateway:app"]
