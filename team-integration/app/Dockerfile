
FROM python:3.12-slim

RUN apt-get update \
    && apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt \
    && useradd -u 10001 -m storage \
    && mkdir /data \
    && chown storage /data

COPY main.py .

USER storage
ENV STORAGE_DIR=/data

EXPOSE 8000

CMD ["gunicorn","--bind","0.0.0.0:8000","--workers","1","--threads","4","main:create_app()"]
