FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=8086 DATABASE=/data/queue.db
WORKDIR /app
RUN useradd --system --uid 10001 queue && mkdir /data && chown queue:queue /data
COPY --chown=queue:queue app.py ./
COPY --chown=queue:queue static ./static
COPY --chown=queue:queue tests ./tests
USER queue
EXPOSE 8086
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8086/health', timeout=2)"
CMD ["python", "app.py"]
