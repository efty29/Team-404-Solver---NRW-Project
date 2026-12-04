FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY app ./app
COPY ui ./ui
COPY data ./data
COPY loadtest ./loadtest
COPY tests ./tests
COPY validate.py start.sh ./
RUN useradd -m nrw && mkdir -p /app/state && chown -R nrw /app/state
USER nrw
EXPOSE 8000 8501
ENV PORT=8501
# One container serves the UI on $PORT (Render sets it) and runs the API internally on 127.0.0.1:8000.
# docker-compose overrides this with separate api/ui commands.
CMD ["bash", "start.sh"]
