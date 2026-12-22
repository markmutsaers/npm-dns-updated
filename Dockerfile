FROM python:3.11-slim
RUN pip install docker requests cryptography
WORKDIR /app
COPY config.py fsutil.py local_ca.py npm_client.py pihole.py dashboard.py favicon.py icons.py sync.py updater.py ./
CMD ["python", "-u", "updater.py"]
