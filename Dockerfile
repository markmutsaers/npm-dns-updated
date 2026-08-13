FROM python:3.11-slim
RUN pip install docker requests
WORKDIR /app
COPY config.py fsutil.py npm_client.py pihole.py dashboard.py sync.py updater.py ./
CMD ["python", "-u", "updater.py"]
