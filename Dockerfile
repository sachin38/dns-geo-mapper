FROM python:3.12-slim

RUN useradd --create-home --uid 1000 mapper && mkdir -p /data && chown mapper:mapper /data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY static ./static

USER mapper
ENV DATA_DIR=/data GEO_DIR=/data/geo
EXPOSE 8088

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python3 -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:%s/healthz'%os.environ.get('LISTEN_PORT','8088'),timeout=4)" || exit 1

CMD ["python3", "-m", "app.main"]
