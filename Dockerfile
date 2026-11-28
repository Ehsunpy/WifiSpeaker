FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir aiohttp>=3.9.0

COPY server.py .
COPY static ./static

EXPOSE 8765

CMD ["python", "server.py", "--port", "8765"]
